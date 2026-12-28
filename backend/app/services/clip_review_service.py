from datetime import datetime, timezone

from fastapi import HTTPException

from sqlalchemy import select

from app.db.session import SessionLocal

from app.services.autopilot_human_service import (
    AutopilotHumanInterventionError,
    apply_human_lifecycle_transition,
)

from app.models import (
    ClipAsset,
    ReviewDecision,
)

from app.services.processing_job_service import (
    begin_queue_transaction,
)

from app.services.clip_library_service import (
    normalize_id,
    serialize_clip,
    clip_query,
)


REVIEWABLE_QUALITY = {
    "passed",
    "passed_with_warnings",
}

TRANSITIONS = {
    "approved": {
        "pending_review": "approved",
    },
    "rejected": {
        "pending_review": "rejected",
    },
    "reopened": {
        "approved": "pending_review",
        "rejected": "pending_review",
    },
}


def serialize_review(review):

    created_at = review.created_at

    if (
        created_at is not None
        and created_at.tzinfo is None
    ):
        created_at = created_at.replace(
            tzinfo=timezone.utc
        )

    return {
        "review_id": review.id,
        "clip_id": review.clip_asset_id,
        "decision": review.decision,
        "previous_status": review.previous_status,
        "new_status": (
            "pending_review"
            if review.decision == "reopened"
            else review.decision
        ),
        "reviewer_type": review.reviewer_type,
        "reviewer_identifier": (
            review.reviewer_identifier
        ),
        "reason": review.reason,
        "created_at": (
            created_at.isoformat()
            if created_at else None
        ),
    }


def apply_review(
    clip_id: str,
    decision: str,
    reason: str | None = None,
    *, confirm_reuse=False, duplicate_of=None,
):

    clip_id = normalize_id(clip_id)

    if decision not in TRANSITIONS:

        raise HTTPException(
            status_code=400,
            detail="Invalid review decision.",
        )

    if reason is not None:

        reason = reason.strip() or None

        if reason and len(reason) > 2000:

            raise HTTPException(
                status_code=400,
                detail="Review reason is too long.",
            )

    with SessionLocal() as db:

        try:

            begin_queue_transaction(db)

            row = db.execute(
                clip_query().where(
                    ClipAsset.id == clip_id
                )
            ).one_or_none()

            if row is None:

                raise HTTPException(
                    status_code=404,
                    detail="Clip not found.",
                )

            clip, candidate, job, video = row

            previous_status = clip.review_status

            if clip.quality_status not in REVIEWABLE_QUALITY:

                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Clip must pass quality control "
                        "before review."
                    ),
                )

            if (
                decision in {"approved", "rejected"}
                and previous_status == decision
            ):

                return {
                    "changed": False,
                    "message": (
                        f"Clip is already {decision}."
                    ),
                    "clip": serialize_clip(*row),
                    "review": None,
                }

            new_status = TRANSITIONS[
                decision
            ].get(previous_status)

            if new_status is None:

                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Cannot apply {decision} "
                        f"to a clip with status "
                        f"{previous_status}."
                    ),
                )

            lifecycle_action = {
                "approved": "approve",
                "rejected": "reject",
                "reopened": "reopen",
            }[decision]

            reviewer = None
            if decision == "rejected" and duplicate_of:
                from app.services.clip_identity import Catalogue
                index = Catalogue(db, video.workspace_id, clip.file_size_bytes)
                if not any(peer.id == duplicate_of and peer.review_status == "approved"
                           for peer in index.siblings(clip.id)):
                    raise HTTPException(409, "The approved copy has changed. Refresh before dismissing.")
                reviewer = "owner:duplicate:" + duplicate_of
                reason = reason or "Dismissed a duplicate of an approved render."

            if decision == "approved":
                from app.services.clip_identity import Catalogue, duplicate_gate
                index = Catalogue(db, video.workspace_id, clip.file_size_bytes, portfolio=True)
                issue = duplicate_gate(db, clip, video.workspace_id, approving=True,
                                       reason=reason, confirmed=confirm_reuse, index=index)
                if confirm_reuse and reason and any(index.conflict(clip.id)):
                    reviewer = index.reuse_identifier(clip.id)
                if issue:
                    raise HTTPException(409, issue.replace("_", " ").capitalize())

            review = ReviewDecision(
                clip_asset_id=clip.id,
                decision=decision,
                previous_status=previous_status,
                reviewer_type="human",
                reviewer_identifier=reviewer,
                reason=reason,
                created_at=datetime.now(timezone.utc),
            )

            db.add(review)
            db.flush()

            try:

                apply_human_lifecycle_transition(
                    db,
                    workspace_id=video.workspace_id,
                    clip=clip,
                    action=lifecycle_action,
                    reason=reason,
                    review_decision_id=review.id,
                )

            except AutopilotHumanInterventionError as exc:

                raise HTTPException(
                    status_code=409,
                    detail=str(exc),
                ) from exc

            clip.review_status = new_status

            clip.updated_at = datetime.now(
                timezone.utc
            )

            db.flush()

            response = {
                "changed": True,
                "message": (
                    f"Clip review updated to "
                    f"{new_status}."
                ),
                "clip": serialize_clip(*row),
                "review": serialize_review(review),
            }

            db.commit()

            return response

        except Exception:

            db.rollback()

            raise


def approve_clip(
    clip_id: str,
    reason: str | None = None,
    *, confirm_reuse=False,
):

    return apply_review(
        clip_id,
        "approved",
        reason, confirm_reuse=confirm_reuse,
    )


def reject_clip(
    clip_id: str,
    reason: str | None = None,
    *, duplicate_of=None,
):

    return apply_review(
        clip_id,
        "rejected",
        reason, duplicate_of=duplicate_of,
    )


def reopen_clip(
    clip_id: str,
    reason: str | None = None,
):

    return apply_review(
        clip_id,
        "reopened",
        reason,
    )


def get_review_history(clip_id: str):

    clip_id = normalize_id(clip_id)

    with SessionLocal() as db:

        clip = db.get(
            ClipAsset,
            clip_id,
        )

        if clip is None:

            raise HTTPException(
                status_code=404,
                detail="Clip not found.",
            )

        reviews = db.scalars(
            select(ReviewDecision)
            .where(
                ReviewDecision.clip_asset_id
                == clip_id
            )
            .order_by(
                ReviewDecision.created_at.asc(),
                ReviewDecision.id.asc(),
            )
        ).all()

        return {
            "clip_id": clip_id,
            "current_status": clip.review_status,
            "count": len(reviews),
            "reviews": [
                serialize_review(review)
                for review in reviews
            ],
        }
