from datetime import datetime, timezone

from sqlalchemy import select, text

from app.services.profile_context import profile_active
from app.services.clip_library_service import clip_query
from app.services.content_rights_verification_service import (
    verify_content_rights, ContentRightsVerificationError,
)
from app.models import (
    Video,
    ClipAsset,
    ClipAutopilot,
    AutopilotPolicy,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_config import (
    deserialize_autopilot_configuration,
    calculate_review_window_minutes,
)

from app.services.autopilot_contracts import (
    AutopilotContractError,
    ReviewWindow,
    TransitionContext,
    validate_transition,
)

from app.services.autopilot_deadline_service import (
    normalize_deadline_timestamp,
)

from app.services.autopilot_eligibility_service import (
    evaluate_autopilot_eligibility,
)


class AutopilotApprovalError(ValueError):
    """Automatic approval could not be safely performed."""


def utc_now():

    return datetime.now(timezone.utc)


def serialize_approval(
    lifecycle,
    *,
    changed,
):

    return {
        "schema_version": "1.0",
        "lifecycle_id": lifecycle.id,
        "clip_asset_id": lifecycle.clip_asset_id,
        "state": lifecycle.state,
        "state_version": lifecycle.state_version,
        "approval_origin": lifecycle.approval_origin,
        "approved_at": (
            normalize_deadline_timestamp(
                lifecycle.approved_at
            ).isoformat()
            if lifecycle.approved_at is not None
            else None
        ),
        "changed": changed,
        "publishing_authorized": False,
    }


def automatically_approve_clip(
    db,
    *,
    workspace_id,
    clip_asset_id,
):

    """
    Automatically approve an eligible clip after its
    persistent review deadline.

    Owns the database transaction.

    Does not create publishing jobs or publish content.
    """

    if (
        db.in_transaction()
        or db.new
        or db.dirty
        or db.deleted
    ):

        raise AutopilotApprovalError(
            "A fresh database session is required."
        )

    if db.get_bind().dialect.name != "sqlite":

        raise AutopilotApprovalError(
            "Database locking strategy not supported."
        )

    try:

        db.execute(text("BEGIN IMMEDIATE"))

        db.expire_all()
        if not profile_active(db, workspace_id):
            raise AutopilotApprovalError("Content profile is paused or archived.")

        eligibility = evaluate_autopilot_eligibility(
            db,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
        )

        clip = db.get(
            ClipAsset,
            eligibility.clip_asset_id,
        )

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id
                == eligibility.clip_asset_id
            )
        ).one_or_none()

        if clip is None or lifecycle is None:

            raise AutopilotApprovalError(
                "Persistent review enrollment is required."
            )

        policy = db.get(
            AutopilotPolicy,
            lifecycle.policy_id,
        )

        if (
            policy is None
            or policy.workspace_id
            != eligibility.workspace_id
        ):

            raise AutopilotApprovalError(
                "Autopilot policy workspace mismatch."
            )

        if (
            lifecycle.human_hold_active
            or lifecycle.state == "held"
            or lifecycle.handoff_at is not None
        ):

            raise AutopilotApprovalError(
                "Human hold or recorded handoff prevents approval."
            )

        if (
            lifecycle.state == "approved"
            and clip.review_status == "approved"
            and lifecycle.approval_origin == "automation"
            and lifecycle.approved_at is not None
        ):

            result = serialize_approval(
                lifecycle,
                changed=False,
            )

            db.commit()

            return result

        if (
            lifecycle.state != "pending_review"
            or clip.review_status != "pending_review"
            or lifecycle.approved_at is not None
            or lifecycle.approval_origin is not None
        ):

            raise AutopilotApprovalError(
                "Clip is not awaiting automatic approval."
            )

        if not eligibility.eligible:

            raise AutopilotApprovalError(
                "Eligibility revalidation failed: "
                + ", ".join(eligibility.blockers)
            )

        if (
            not policy.is_active
            or lifecycle.policy_id != eligibility.policy_id
            or lifecycle.score_id != eligibility.score_id
        ):

            raise AutopilotApprovalError(
                "Enrollment policy or score is outdated."
            )

        configuration = (
            deserialize_autopilot_configuration(
                policy.configuration
            )
        )

        if (
            not configuration.enabled
            or not configuration.automatic_approval_enabled
            or configuration.human_review_required
        ):

            raise AutopilotApprovalError(
                "Automatic approval is disabled."
            )

        duration = calculate_review_window_minutes(
            overall_score=eligibility.overall_score,
            eligibility_status=(
                eligibility.scoring_eligibility_status
            ),
            configuration=configuration,
        )

        if (
            duration is None
            or duration != lifecycle.review_duration_minutes
        ):

            raise AutopilotApprovalError(
                "Stored review duration is inconsistent."
            )

        if (
            lifecycle.review_started_at is None
            or lifecycle.review_deadline_at is None
        ):

            raise AutopilotApprovalError(
                "Persistent review window is missing."
            )

        window = ReviewWindow(
            started_at=normalize_deadline_timestamp(
                lifecycle.review_started_at
            ),
            deadline_at=normalize_deadline_timestamp(
                lifecycle.review_deadline_at
            ),
            duration_minutes=(
                lifecycle.review_duration_minutes
            ),
        )

        now = utc_now()

        if not window.is_due(now):

            raise AutopilotApprovalError(
                "Review deadline has not been reached."
            )

        # Approval and later handoff are independent transactions. Rights can
        # expire or be revoked between them, so verify at both boundaries.
        video = db.execute(clip_query().where(
            ClipAsset.id == clip.id, Video.workspace_id == workspace_id
        )).one()[3]
        try:
            rights = verify_content_rights(
                db, workspace_id=workspace_id, video_id=video.id,
                now=now, commercial_use_required=True,
            )
        except ContentRightsVerificationError as exc:
            raise AutopilotApprovalError("Rights verification failed.") from exc
        if (not rights.confirmed or not rights.evidence_id
                or rights.workspace_id != workspace_id or rights.video_id != video.id
                or rights.commercial_use_required is not True):
            raise AutopilotApprovalError("Current source rights are required.")

        transition = validate_transition(
            current_state=lifecycle.state,
            event="automatic_approve",
            actor="automation",
            context=TransitionContext(
                eligibility_confirmed=True,
                autopilot_enabled=configuration.enabled,
                automatic_approval_enabled=(
                    configuration.automatic_approval_enabled
                ),
                human_review_required=(
                    configuration.human_review_required
                ),
                human_hold_active=False,
                handoff_recorded=False,
                review_status=clip.review_status,
                review_window=window,
                now=now,
            ),
        )

        reason = (
            "Adaptive review deadline reached. "
            "Current eligibility successfully revalidated."
        )

        review = ReviewDecision(
            clip_asset_id=clip.id,
            decision="approved",
            previous_status=clip.review_status,
            reviewer_type="automation",
            reviewer_identifier="clipflow-autopilot",
            reason=reason,
            created_at=now,
        )

        db.add(review)

        clip.review_status = "approved"

        clip.updated_at = now

        lifecycle.state = transition.new_state.value

        lifecycle.state_version += 1

        lifecycle.approval_origin = "automation"

        lifecycle.approved_at = now

        lifecycle.updated_at = now

        lifecycle.blockers = []

        db.flush()

        event = AutopilotEvent(
            clip_autopilot_id=lifecycle.id,
            previous_state=transition.previous_state.value,
            new_state=transition.new_state.value,
            event=transition.event.value,
            actor="automation",
            reason=reason,
            state_version=lifecycle.state_version,
            created_at=now,
            event_metadata={
                "policy_id": policy.id,
                "policy_version": policy.version,
                "content_rights_evidence_id": rights.evidence_id,
                "score_id": eligibility.score_id,
                "review_decision_id": review.id,
                "overall_score": eligibility.overall_score,
                "confidence_score": eligibility.confidence_score,
                "review_started_at": (
                    window.started_at.isoformat()
                ),
                "review_deadline_at": (
                    window.deadline_at.isoformat()
                ),
                "approved_at": now.isoformat(),
                "score_validation_passed": (
                    eligibility.score_validation_passed
                ),
                "media_validation_passed": (
                    eligibility.media_validation_passed
                ),
            },
        )

        db.add(event)

        db.flush()

        result = serialize_approval(
            lifecycle,
            changed=True,
        )

        db.commit()

        return result

    except AutopilotContractError as exc:

        db.rollback()

        raise AutopilotApprovalError(
            str(exc)
        ) from exc

    except Exception:

        db.rollback()

        raise
