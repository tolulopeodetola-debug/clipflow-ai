from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.services.profile_context import profile_active
from app.models import (
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
)

from app.services.autopilot_config import (
    deserialize_autopilot_configuration,
    calculate_review_window_minutes,
)

from app.services.autopilot_contracts import (
    TransitionContext,
    validate_transition,
)

from app.services.autopilot_eligibility_service import (
    evaluate_autopilot_eligibility,
)


class AutopilotDeadlineError(ValueError):
    """Invalid automatic review enrollment."""


def normalize_deadline_timestamp(value):

    if not isinstance(value, datetime):
        raise AutopilotDeadlineError(
            "Invalid review timestamp."
        )

    # SQLite returns persisted UTC timestamps
    # without timezone information.
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def serialize_deadline(lifecycle, *, created):

    return {
        "schema_version": "1.0",
        "lifecycle_id": lifecycle.id,
        "clip_asset_id": lifecycle.clip_asset_id,
        "policy_id": lifecycle.policy_id,
        "score_id": lifecycle.score_id,
        "state": lifecycle.state,
        "state_version": lifecycle.state_version,
        "review_started_at": (
            normalize_deadline_timestamp(
                lifecycle.review_started_at
            ).isoformat()
        ),
        "review_deadline_at": (
            normalize_deadline_timestamp(
                lifecycle.review_deadline_at
            ).isoformat()
        ),
        "review_duration_minutes": (
            lifecycle.review_duration_minutes
        ),
        "created": created,
        "automatic_approval_authorized": False,
        "publishing_authorized": False,
    }


def enroll_clip_for_review(
    db,
    *,
    workspace_id,
    clip_asset_id,
):

    """
    Enroll an eligible clip into automatic review.

    Owns its transaction. Requires a clean session.

    Never approves a clip or creates publishing jobs.
    """

    if db.in_transaction():
        raise AutopilotDeadlineError(
            "Enrollment requires a fresh transaction."
        )

    if db.new or db.dirty or db.deleted:
        raise AutopilotDeadlineError(
            "Enrollment requires a clean session."
        )

    if db.get_bind().dialect.name != "sqlite":
        raise AutopilotDeadlineError(
            "Database locking strategy not supported."
        )

    try:

        db.execute(text("BEGIN IMMEDIATE"))

        db.expire_all()
        if not profile_active(db, workspace_id):
            raise AutopilotDeadlineError("Content profile is paused or archived.")

        eligibility = evaluate_autopilot_eligibility(
            db,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
        )

        if not eligibility.eligible:
            raise AutopilotDeadlineError(
                "Clip is not eligible: "
                + ", ".join(eligibility.blockers)
            )

        if eligibility.review_status != "pending_review":
            raise AutopilotDeadlineError(
                "Clip is not pending human review."
            )

        policy = db.get(
            AutopilotPolicy,
            eligibility.policy_id,
        )

        if (
            policy is None
            or policy.workspace_id != eligibility.workspace_id
            or not policy.is_active
        ):
            raise AutopilotDeadlineError(
                "Active autopilot policy unavailable."
            )

        configuration = (
            deserialize_autopilot_configuration(
                policy.configuration
            )
        )

        duration = calculate_review_window_minutes(
            overall_score=eligibility.overall_score,
            eligibility_status=(
                eligibility.scoring_eligibility_status
            ),
            configuration=configuration,
        )

        if duration is None:
            raise AutopilotDeadlineError(
                "Automatic review deadline is disabled."
            )

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id
                == eligibility.clip_asset_id
            )
        ).one_or_none()

        if (
            lifecycle is not None
            and lifecycle.state != "awaiting_eligibility"
        ):

            if lifecycle.state != "pending_review":
                raise AutopilotDeadlineError(
                    "Existing lifecycle requires reconciliation."
                )

            if (
                lifecycle.policy_id != policy.id
                or lifecycle.score_id != eligibility.score_id
                or lifecycle.human_hold_active
                or lifecycle.handoff_at is not None
            ):
                raise AutopilotDeadlineError(
                    "Existing lifecycle is inconsistent."
                )

            started = normalize_deadline_timestamp(
                lifecycle.review_started_at
            )

            deadline = normalize_deadline_timestamp(
                lifecycle.review_deadline_at
            )

            if (
                lifecycle.review_duration_minutes
                != duration
                or deadline != started + timedelta(
                    minutes=duration
                )
            ):
                raise AutopilotDeadlineError(
                    "Existing review window is inconsistent."
                )

            result = serialize_deadline(
                lifecycle,
                created=False,
            )

            db.commit()

            return result

        now = datetime.now(timezone.utc)

        deadline = now + timedelta(
            minutes=duration
        )

        transition = validate_transition(
            current_state="awaiting_eligibility",
            event="eligibility_passed",
            actor="system",
            context=TransitionContext(
                eligibility_confirmed=True,
                autopilot_enabled=configuration.enabled,
                automatic_approval_enabled=(
                    configuration.automatic_approval_enabled
                ),
                human_review_required=(
                    configuration.human_review_required
                ),
                review_status=eligibility.review_status,
                now=now,
            ),
        )

        if lifecycle is None:

            lifecycle = ClipAutopilot(
                clip_asset_id=eligibility.clip_asset_id,
                policy_id=policy.id,
                score_id=eligibility.score_id,
                state="awaiting_eligibility",
                state_version=1,
                blockers=[],
                human_hold_active=False,
            )

            db.add(lifecycle)

            db.flush()

        else:

            if (
                lifecycle.state != "awaiting_eligibility"
                or lifecycle.policy_id != policy.id
                or lifecycle.human_hold_active
                or lifecycle.handoff_at is not None
                or lifecycle.approved_at is not None
                or lifecycle.approval_origin is not None
                or lifecycle.review_started_at is not None
                or lifecycle.review_deadline_at is not None
                or lifecycle.review_duration_minutes is not None
            ):

                raise AutopilotDeadlineError(
                    "Existing lifecycle cannot be safely reenrolled."
                )

            lifecycle.score_id = eligibility.score_id

            lifecycle.blockers = []

        lifecycle.state = transition.new_state.value

        lifecycle.state_version += 1

        lifecycle.review_started_at = now

        lifecycle.review_deadline_at = deadline

        lifecycle.review_duration_minutes = duration

        lifecycle.updated_at = now

        event = AutopilotEvent(
            clip_autopilot_id=lifecycle.id,
            previous_state=transition.previous_state.value,
            new_state=transition.new_state.value,
            event=transition.event.value,
            actor=transition.actor.value,
            reason="Clip passed automatic review enrollment.",
            state_version=lifecycle.state_version,
            created_at=now,
            event_metadata={
                "policy_id": policy.id,
                "policy_version": policy.version,
                "score_id": eligibility.score_id,
                "overall_score": eligibility.overall_score,
                "confidence_score": eligibility.confidence_score,
                "review_duration_minutes": duration,
                "review_started_at": now.isoformat(),
                "review_deadline_at": deadline.isoformat(),
            },
        )

        db.add(event)

        db.flush()

        result = serialize_deadline(
            lifecycle,
            created=True,
        )

        db.commit()

        return result

    except Exception:

        db.rollback()

        raise
