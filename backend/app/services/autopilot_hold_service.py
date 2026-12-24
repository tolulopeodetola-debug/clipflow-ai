from uuid import UUID

from sqlalchemy import select, text

from app.models import (
    ClipAsset,
    Candidate,
    ProcessingJob,
    Video,
    AutopilotPolicy,
    ClipAutopilot,
)

from app.services.autopilot_human_service import (
    AutopilotHumanInterventionError,
    apply_human_lifecycle_transition,
    normalize_reason,
)


class AutopilotHoldError(ValueError):
    """Invalid persistent hold operation."""


def normalize_id(value):

    try:

        return str(UUID(str(value)))

    except (ValueError, TypeError, AttributeError) as exc:

        raise AutopilotHoldError(
            "Invalid identifier."
        ) from exc


def apply_clip_hold(
    db,
    *,
    workspace_id,
    clip_asset_id,
    action,
    reason=None,
):

    """
    Apply a persistent human hold or release.

    Owns the database transaction.

    Never changes the clip review decision or
    authorizes automatic approval or publishing.
    """

    if action not in {"hold", "release"}:

        raise AutopilotHoldError(
            "Invalid hold operation."
        )

    workspace_id = normalize_id(workspace_id)

    clip_asset_id = normalize_id(clip_asset_id)

    reason = normalize_reason(reason)

    if (
        db.in_transaction()
        or db.new
        or db.dirty
        or db.deleted
    ):

        raise AutopilotHoldError(
            "A fresh database session is required."
        )

    if db.get_bind().dialect.name != "sqlite":

        raise AutopilotHoldError(
            "Database locking strategy not supported."
        )

    try:

        db.execute(text("BEGIN IMMEDIATE"))

        db.expire_all()

        clip = db.scalars(
            select(ClipAsset)
            .join(
                Candidate,
                ClipAsset.candidate_id == Candidate.id,
            )
            .join(
                ProcessingJob,
                Candidate.processing_job_id
                == ProcessingJob.id,
            )
            .join(
                Video,
                ProcessingJob.video_id == Video.id,
            )
            .where(
                ClipAsset.id == clip_asset_id,
                Video.workspace_id == workspace_id,
            )
        ).one_or_none()

        if clip is None:

            raise AutopilotHoldError(
                "Clip not found in workspace."
            )

        if clip.review_status not in {
            "pending_review",
            "approved",
        }:

            raise AutopilotHoldError(
                "Clip review status does not permit this operation."
            )

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id == clip.id
            )
        ).one_or_none()

        if lifecycle is None:

            if action == "release":

                raise AutopilotHoldError(
                    "Clip has no persistent hold."
                )

            if clip.review_status == "approved":

                raise AutopilotHoldError(
                    "Approved clip requires lifecycle reconciliation."
                )

            policies = db.scalars(
                select(AutopilotPolicy).where(
                    AutopilotPolicy.workspace_id
                    == workspace_id,
                    AutopilotPolicy.is_active.is_(True),
                )
            ).all()

            if len(policies) != 1:

                raise AutopilotHoldError(
                    "Exactly one active autopilot policy is required."
                )

            lifecycle = ClipAutopilot(
                clip_asset_id=clip.id,
                policy_id=policies[0].id,
                score_id=None,
                state="awaiting_eligibility",
                state_version=1,
                human_hold_active=False,
                blockers=[],
            )

            db.add(lifecycle)

            db.flush()

        if (
            action == "release"
            and clip.review_status == "approved"
        ):

            if (
                lifecycle.state != "held"
                or not lifecycle.human_hold_active
                or lifecycle.approved_at is None
                or lifecycle.approval_origin not in {
                    "human",
                    "automation",
                }
                or lifecycle.handoff_at is not None
            ):

                raise AutopilotHoldError(
                    "Approved hold has inconsistent approval records."
                )

        result = apply_human_lifecycle_transition(
            db,
            workspace_id=workspace_id,
            clip=clip,
            action=action,
            reason=reason,
        )

        if result is None:

            raise AutopilotHoldError(
                "Persistent lifecycle was not updated."
            )

        db.commit()

        return result

    except AutopilotHumanInterventionError as exc:

        db.rollback()

        raise AutopilotHoldError(
            str(exc)
        ) from exc

    except Exception:

        db.rollback()

        raise
