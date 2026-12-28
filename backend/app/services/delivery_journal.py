"""Internal transaction boundary for future authorized adapters. No provider calls."""
import random
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.models import DeliveryEvent, Destination, ExportPlan, PublishingHandoff

MAX_ATTEMPTS = 4


class DeliveryBlocked(ValueError):
    pass


def latest(db, plan_id):
    return db.scalar(select(DeliveryEvent).where(DeliveryEvent.plan_id == plan_id)
                     .order_by(DeliveryEvent.sequence.desc()).limit(1))


def locked_plan(db, workspace, plan_id):
    db.execute(text("BEGIN IMMEDIATE"))
    plan = db.scalar(select(ExportPlan).join(Destination).join(
        PublishingHandoff, PublishingHandoff.id == ExportPlan.handoff_id).where(
        ExportPlan.id == plan_id, Destination.workspace_id == workspace,
        PublishingHandoff.workspace_id == workspace))
    if not plan:
        raise DeliveryBlocked("Plan unavailable.")
    return plan


def _append(db, plan_id, previous, state, now, retry_after=None, remote_id=None, *, media_sha256=None):
    attempt = previous.attempt if previous else 0
    event = DeliveryEvent(plan_id=plan_id, sequence=previous.sequence + 1 if previous else 1,
                          attempt=attempt + int(state == "submitting"), state=state,
                          recorded_at=now, media_sha256=media_sha256, retry_after=retry_after, remote_id=remote_id)
    db.add(event)
    db.flush()
    return dict(event_id=event.id, request_id=plan_id, attempt=event.attempt, state=state,
                retry_after=retry_after, remote_id=remote_id)


def claim(factory, workspace, plan_id, authorize, *, prepared_digest=None):
    """Commit before submission. An interrupted claim requires read-only reconciliation."""
    with factory.begin() as db:
        plan = locked_plan(db, workspace, plan_id)
        now = datetime.now(timezone.utc)
        prior = latest(db, plan_id)
        if prior and (prior.state != "retry_wait" or not prior.retry_after
                      or prior.retry_after.replace(tzinfo=timezone.utc) > now
                      or prior.attempt >= MAX_ATTEMPTS):
            raise DeliveryBlocked("Submission already claimed, deferred or closed.")
        when = plan.planned_at.replace(tzinfo=timezone.utc)
        if plan.status != "planned" or when > now:
            raise DeliveryBlocked("Plan is inactive or not due.")
        from app.services.profile_context import profile_active
        from app.services.worker_controls import publishing_paused
        if not profile_active(db, workspace):
            raise DeliveryBlocked("Content profile is paused or archived.")
        if publishing_paused(db.get(Destination, plan.destination_id).platform):
            raise DeliveryBlocked("Publishing paused by owner.")
        if authorize(db, plan) is not True:
            raise DeliveryBlocked("Specific destination authorization required.")
        from app.api.distribution import validate_handoff
        from app.services.test_crowd_service import require_nomination
        handoff = db.get(PublishingHandoff, plan.handoff_id)
        path = validate_handoff(db, workspace, handoff, when)
        digest = require_nomination(db, workspace, handoff.clip_asset_id,
                                    db.get(Destination, plan.destination_id).platform, path)
        if prepared_digest is not None and digest != prepared_digest:
            raise DeliveryBlocked("Prepared media differs from the nominated render.")
        return _append(db, plan_id, prior, "submitting", now, media_sha256=digest)


def record(factory, workspace, plan_id, expected_event, outcome, *, remote_id=None, wait_seconds=0):
    """Accept normalized adapter outcomes only. Unknown writes never become retryable."""
    with factory.begin() as db:
        locked_plan(db, workspace, plan_id)
        prior = latest(db, plan_id)
        if not prior or prior.id != expected_event:
            raise DeliveryBlocked("Stale delivery result.")
        allowed = {
            "submitting": {"accepted", "unknown", "throttled", "denied", "expired"},
            "unknown": {"accepted"},
            "accepted": {"verified", "rejected"},
        }
        if outcome not in allowed.get(prior.state, set()):
            raise DeliveryBlocked("Invalid delivery transition.")
        if outcome in {"accepted", "verified", "rejected"}:
            if not isinstance(remote_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", remote_id):
                raise DeliveryBlocked("A provider identifier is required.")
            if prior.remote_id and prior.remote_id != remote_id:
                raise DeliveryBlocked("Receipt identity mismatch.")
        elif remote_id is not None:
            raise DeliveryBlocked("Unexpected provider identifier.")
        now = datetime.now(timezone.utc)
        retry = None
        if outcome == "throttled":
            if type(wait_seconds) is not int or not 0 <= wait_seconds <= 86400:
                raise DeliveryBlocked("Invalid provider delay.")
            if prior.attempt >= MAX_ATTEMPTS:
                outcome = "exhausted"
            else:
                outcome = "retry_wait"
                delay = max(wait_seconds, 30 * 2 ** (prior.attempt - 1))
                retry = now + timedelta(seconds=delay + random.uniform(0, 10))
        return _append(db, plan_id, prior, outcome, now, retry, remote_id)


def delivery_summary(db, workspace):
    """Latest state per plan, without credentials, provider IDs or inferred views."""
    from sqlalchemy import func

    current = (select(DeliveryEvent.plan_id, func.max(DeliveryEvent.sequence).label("sequence"))
               .group_by(DeliveryEvent.plan_id).subquery())
    rows = db.execute(select(DeliveryEvent.state, func.count())
        .join(current, (DeliveryEvent.plan_id == current.c.plan_id)
              & (DeliveryEvent.sequence == current.c.sequence))
        .join(ExportPlan, ExportPlan.id == DeliveryEvent.plan_id)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .join(PublishingHandoff, PublishingHandoff.id == ExportPlan.handoff_id)
        .where(Destination.workspace_id == workspace, PublishingHandoff.workspace_id == workspace)
        .group_by(DeliveryEvent.state))
    states = dict(rows.all())
    return {"delivery_states": states,
            "awaiting_reconciliation": sum(states.get(k, 0) for k in ("submitting", "unknown", "accepted")),
            "verified_posts": states.get("verified") or None}
