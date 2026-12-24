from datetime import datetime, timezone

from sqlalchemy import select, text

from app.models import (
    AutopilotRetry,
    AutopilotPolicy,
    ClipAsset,
    Candidate,
    ProcessingJob,
    Video,
)

from app.services.autopilot_retry_contracts import (
    calculate_retry_schedule,
    normalize_retry_timestamp,
)


class AutopilotRetryPersistenceError(ValueError):
    """Invalid persistent retry operation."""


VALID_ACTIONS = {
    "enroll",
    "automatic_approve",
}

SUCCESS_OUTCOMES = {
    "enrolled",
    "approved",
    "unchanged",
}

FAILURE_OUTCOMES = {
    "blocked",
    "failed",
}


def utc_now():

    return datetime.now(timezone.utc)


def stored_timestamp(value):

    if value.tzinfo is None:

        value = value.replace(
            tzinfo=timezone.utc
        )

    return normalize_retry_timestamp(value)


def retry_query(
    *,
    clip_asset_id,
    policy_id,
    action,
):

    return select(AutopilotRetry).where(
        AutopilotRetry.clip_asset_id == clip_asset_id,
        AutopilotRetry.policy_id == policy_id,
        AutopilotRetry.action == action,
    )


def validate_scope(
    db,
    *,
    workspace_id,
    clip_asset_id,
    policy_id,
):

    policy = db.get(
        AutopilotPolicy,
        policy_id,
    )

    if (
        policy is None
        or policy.workspace_id != workspace_id
    ):

        raise AutopilotRetryPersistenceError(
            "Retry policy does not belong to workspace."
        )

    clip = db.scalar(
        select(ClipAsset)
        .join(
            Candidate,
            ClipAsset.candidate_id == Candidate.id,
        )
        .join(
            ProcessingJob,
            Candidate.processing_job_id == ProcessingJob.id,
        )
        .join(
            Video,
            ProcessingJob.video_id == Video.id,
        )
        .where(
            ClipAsset.id == clip_asset_id,
            Video.workspace_id == workspace_id,
        )
    )

    if clip is None:

        raise AutopilotRetryPersistenceError(
            "Retry clip does not belong to workspace."
        )


def serialize_retry(retry):

    return {
        "schema_version": "1.0",
        "retry_id": retry.id,
        "clip_asset_id": retry.clip_asset_id,
        "policy_id": retry.policy_id,
        "action": retry.action,
        "last_outcome": retry.last_outcome,
        "consecutive_failures": (
            retry.consecutive_failures
        ),
        "last_attempted_at": stored_timestamp(
            retry.last_attempted_at
        ).isoformat(),
        "next_retry_at": stored_timestamp(
            retry.next_retry_at
        ).isoformat(),
        "last_error": retry.last_error,
        "automatic_approval_authorized": False,
        "publishing_authorized": False,
    }


def record_retry_outcome(
    db,
    *,
    workspace_id,
    clip_asset_id,
    policy_id,
    action,
    outcome,
    attempted_at=None,
    reason=None,
):

    if (
        type(action) is not str
        or action not in VALID_ACTIONS
    ):

        raise AutopilotRetryPersistenceError(
            "Unsupported retry action."
        )

    if (
        type(outcome) is not str
        or outcome not in (
            SUCCESS_OUTCOMES | FAILURE_OUTCOMES
        )
    ):

        raise AutopilotRetryPersistenceError(
            "Unsupported retry outcome."
        )

    if (
        outcome == "approved"
        and action != "automatic_approve"
    ) or (
        outcome == "enrolled"
        and action != "enroll"
    ):

        raise AutopilotRetryPersistenceError(
            "Outcome does not match retry action."
        )

    if reason is not None and not isinstance(
        reason, str
    ):

        raise AutopilotRetryPersistenceError(
            "Retry reason must be a string."
        )

    attempted_at = normalize_retry_timestamp(
        utc_now()
        if attempted_at is None
        else attempted_at
    )

    if (
        db.in_transaction()
        or db.new
        or db.dirty
        or db.deleted
    ):

        raise AutopilotRetryPersistenceError(
            "Retry persistence requires a fresh session."
        )

    if db.get_bind().dialect.name != "sqlite":

        raise AutopilotRetryPersistenceError(
            "Retry persistence currently requires SQLite."
        )

    try:

        db.execute(text("BEGIN IMMEDIATE"))

        db.expire_all()

        validate_scope(
            db,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
            policy_id=policy_id,
        )

        retry = db.scalar(
            retry_query(
                clip_asset_id=clip_asset_id,
                policy_id=policy_id,
                action=action,
            )
        )

        if retry is not None:

            previous_attempt = stored_timestamp(
                retry.last_attempted_at
            )

            if attempted_at <= previous_attempt:

                result = {
                    "changed": False,
                    "stale": True,
                    "cleared": False,
                    "retry": serialize_retry(retry),
                }

                db.commit()

                return result

        if outcome in SUCCESS_OUTCOMES:

            cleared = retry is not None

            if retry is not None:

                db.delete(retry)

            db.commit()

            return {
                "changed": cleared,
                "stale": False,
                "cleared": cleared,
                "retry": None,
            }

        previous_failures = (
            retry.consecutive_failures
            if retry is not None
            else 0
        )

        schedule = calculate_retry_schedule(
            outcome=outcome,
            previous_failures=previous_failures,
            attempted_at=attempted_at,
        )

        if retry is None:

            retry = AutopilotRetry(
                clip_asset_id=clip_asset_id,
                policy_id=policy_id,
                action=action,
                created_at=attempted_at,
            )

            db.add(retry)

        retry.last_outcome = outcome

        retry.consecutive_failures = (
            schedule.consecutive_failures
        )

        retry.last_attempted_at = (
            schedule.attempted_at
        )

        retry.next_retry_at = schedule.retry_at

        retry.last_error = (
            (reason or "").strip()
            or "Autopilot operation deferred."
        )[:1000]

        retry.updated_at = attempted_at

        db.flush()

        result = {
            "changed": True,
            "stale": False,
            "cleared": False,
            "retry": serialize_retry(retry),
        }

        db.commit()

        return result

    except Exception:

        db.rollback()

        raise
