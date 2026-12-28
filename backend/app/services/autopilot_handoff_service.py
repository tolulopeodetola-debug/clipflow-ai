from dataclasses import replace
from uuid import uuid4

from app.services.profile_context import active_policy_workspace, profile_active
from sqlalchemy import select, text

from app.models import (
    ClipAsset,
    Video,
    ClipAutopilot,
    AutopilotPolicy,
    AutopilotEvent,
    PublishingHandoff,
    ReviewDecision,
)

from app.services.clip_library_service import clip_query

from app.services.autopilot_eligibility_service import (
    normalize_identifier,
)

from app.services.autopilot_contracts import (
    TransitionContext,
    validate_transition,
)

from app.services.autopilot_readiness_service import (
    evaluate_database_readiness,
)

from app.services.autopilot_deadline_service import (
    normalize_deadline_timestamp,
)


class AutopilotHandoffError(ValueError):
    """Publishing handoff could not be safely completed."""


def serialize_handoff(record, *, changed):

    return {
        "schema_version": "1.0",
        "scope": "internal_publishing_handoff",
        "handoff_id": record.id,
        "workspace_id": record.workspace_id,
        "clip_asset_id": record.clip_asset_id,
        "lifecycle_id": record.clip_autopilot_id,
        "policy_id": record.policy_id,
        "score_id": record.score_id,
        "review_decision_id": record.review_decision_id,
        "approval_event_id": record.approval_event_id,
        "approval_origin": record.approval_origin,
        "state": "queued",
        "state_version": record.lifecycle_version,
        "created_at": normalize_deadline_timestamp(
            record.created_at
        ).isoformat(),
        "changed": changed,
        "handoff_created": changed,
        "publishing_authorized": False,
        "platform_validation": "not_performed",
    }


def require_latest_human_approval(db, clip_id):
    decisions = db.scalars(
        select(ReviewDecision).where(ReviewDecision.clip_asset_id == clip_id)
        .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc()).limit(2)
        .execution_options(populate_existing=True)
    ).all()
    if (not decisions or decisions[0].decision != "approved"
            or decisions[0].reviewer_type != "human"
            or (len(decisions) > 1 and decisions[0].created_at == decisions[1].created_at)):
        raise AutopilotHandoffError("The latest decision must be a documented human approval.")
    return decisions[0]


def verify_existing_handoff(
    db,
    *,
    record,
    lifecycle,
    clip,
    workspace_id,
):

    if (
        lifecycle is None
        or record.withdrawn_at is not None
        or record.workspace_id != workspace_id
        or record.clip_asset_id != clip.id
        or record.clip_autopilot_id != lifecycle.id
        or record.policy_id != lifecycle.policy_id
        or record.score_id != lifecycle.score_id
        or record.lifecycle_version != lifecycle.state_version
        or record.approval_origin != lifecycle.approval_origin
        or lifecycle.state != "queued"
        or lifecycle.human_hold_active
        or lifecycle.handoff_at is None
        or clip.review_status != "approved"
        or normalize_deadline_timestamp(record.created_at)
            != normalize_deadline_timestamp(lifecycle.handoff_at)
        or normalize_deadline_timestamp(record.approved_at)
            != normalize_deadline_timestamp(lifecycle.approved_at)
    ):

        raise AutopilotHandoffError(
            "Existing handoff identity is inconsistent."
        )

    if isinstance(record.policy_snapshot, dict) and record.policy_snapshot.get("mode") == "owner_direct":
        decision = require_latest_human_approval(db, clip.id)
        if (decision.id != record.review_decision_id or record.approval_origin != "human"
                or normalize_deadline_timestamp(decision.created_at) != normalize_deadline_timestamp(record.approved_at)):
            raise AutopilotHandoffError("Owner approval changed. Review this handoff.")

    events = db.scalars(
        select(AutopilotEvent)
        .where(
            AutopilotEvent.clip_autopilot_id
            == lifecycle.id,
            AutopilotEvent.state_version.in_([
                lifecycle.state_version - 1,
                lifecycle.state_version,
            ]),
        )
        .order_by(
            AutopilotEvent.state_version.asc()
        )
    ).all()

    if len(events) != 2:

        raise AutopilotHandoffError(
            "Handoff event history is incomplete."
        )

    expected = (
        (
            "request_handoff",
            "approved",
            "handoff_pending",
        ),
        (
            "handoff_completed",
            "handoff_pending",
            "queued",
        ),
    )

    for event, specification in zip(events, expected):

        event_name, previous_state, new_state = specification

        if (
            event.event != event_name
            or event.actor != "system"
            or event.previous_state != previous_state
            or event.new_state != new_state
            or not isinstance(event.event_metadata, dict)
            or event.event_metadata.get("handoff_id")
                != record.id
            or normalize_deadline_timestamp(event.created_at)
                != normalize_deadline_timestamp(record.created_at)
        ):

            raise AutopilotHandoffError(
                "Handoff event history is inconsistent."
            )

    snapshot = record.readiness_snapshot

    if (
        not isinstance(snapshot, dict)
        or not isinstance(snapshot.get("checks"), dict)
        or len(snapshot["checks"]) != 16
        or not all(
            value is True
            for value in snapshot["checks"].values()
        )
        or snapshot.get("workspace_id") != workspace_id
        or snapshot.get("clip_asset_id") != clip.id
        or snapshot.get("lifecycle_id") != lifecycle.id
        or snapshot.get("policy_id") != record.policy_id
        or snapshot.get("score_id") != record.score_id
        or snapshot.get("publishing_authorized") is not False
    ):

        raise AutopilotHandoffError(
            "Existing readiness snapshot is inconsistent."
        )


def create_publishing_handoff(
    db,
    *,
    workspace_id,
    clip_asset_id,
):

    """
    Atomically transfer an approved clip into the
    internal publishing queue.

    Owns the transaction.

    Does not publish to external platforms.
    """

    if (
        db.in_transaction()
        or db.new
        or db.dirty
        or db.deleted
    ):

        raise AutopilotHandoffError(
            "A fresh database session is required."
        )

    if db.get_bind().dialect.name != "sqlite":

        raise AutopilotHandoffError(
            "Database locking strategy not supported."
        )

    workspace_id = normalize_identifier(
        workspace_id,
        "workspace_id",
    )

    clip_asset_id = normalize_identifier(
        clip_asset_id,
        "clip_asset_id",
    )

    try:

        db.execute(text("BEGIN IMMEDIATE"))

        db.expire_all()
        if not profile_active(db, workspace_id):
            raise AutopilotHandoffError("Content profile is paused or archived.")

        row = db.execute(
            clip_query().where(
                ClipAsset.id == clip_asset_id,
                Video.workspace_id == workspace_id,
            )
        ).one_or_none()

        if row is None:

            raise AutopilotHandoffError(
                "Clip not found in workspace."
            )

        clip, candidate, job, video = row

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        existing = db.scalars(
            select(PublishingHandoff).where(
                PublishingHandoff.withdrawn_at.is_(None),
                PublishingHandoff.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        if existing is not None:

            verify_existing_handoff(
                db,
                record=existing,
                lifecycle=lifecycle,
                clip=clip,
                workspace_id=workspace_id,
            )

            result = serialize_handoff(
                existing,
                changed=False,
            )

            db.commit()

            return result

        if lifecycle is None:

            raise AutopilotHandoffError(
                "Persistent autopilot lifecycle is required."
            )

        if (
            lifecycle.state != "approved"
            or lifecycle.handoff_at is not None
            or lifecycle.human_hold_active
        ):

            raise AutopilotHandoffError(
                "Clip lifecycle does not permit handoff."
            )

        readiness = evaluate_database_readiness(
            db,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
        )

        if not readiness.ready:

            raise AutopilotHandoffError(
                "Mandatory readiness failed: "
                + ", ".join(readiness.blockers)
            )

        snapshot = readiness.to_dict()

        if (
            len(snapshot["checks"]) != 16
            or not all(
                value is True
                for value in snapshot["checks"].values()
            )
            or snapshot["publishing_authorized"] is not False
        ):

            raise AutopilotHandoffError(
                "Mandatory readiness result is inconsistent."
            )

        provenance = readiness.approval_provenance

        rights = readiness.content_rights

        policy = db.get(
            AutopilotPolicy,
            readiness.policy_id,
        )

        if (
            provenance is None
            or rights is None
            or not rights.confirmed
            or not rights.evidence_id
            or readiness.score_id is None
            or readiness.workspace_id != workspace_id
            or readiness.clip_asset_id != clip_asset_id
            or readiness.video_id != video.id
            or readiness.lifecycle_id != lifecycle.id
            or readiness.policy_id != lifecycle.policy_id
            or provenance.lifecycle_version
                != lifecycle.state_version
            or policy is None
            or policy.workspace_id != workspace_id
            or not policy.is_active
        ):

            raise AutopilotHandoffError(
                "Handoff evidence identity is inconsistent."
            )

        now = readiness.evaluated_at

        handoff_id = str(uuid4())

        initial_version = lifecycle.state_version

        context = TransitionContext(
            eligibility_confirmed=True,
            autopilot_enabled=True,
            automatic_queue_handoff_enabled=True,
            mandatory_readiness_confirmed=True,
            handoff_recorded=False,
            human_hold_active=False,
            review_status=clip.review_status,
            existing_approval_confirmed=True,
            now=now,
        )

        requested = validate_transition(
            current_state=lifecycle.state,
            event="request_handoff",
            actor="system",
            context=context,
        )

        lifecycle.state = requested.new_state.value

        lifecycle.state_version = initial_version + 1

        lifecycle.score_id = readiness.score_id

        lifecycle.blockers = []

        event_metadata = {
            "handoff_id": handoff_id,
            "workspace_id": workspace_id,
            "policy_id": policy.id,
            "score_id": readiness.score_id,
            "review_decision_id": (
                provenance.review_decision_id
            ),
            "approval_event_id": (
                provenance.approval_event_id
            ),
            "content_rights_evidence_id": (
                rights.evidence_id
            ),
            "publishing_authorized": False,
        }

        db.add(
            AutopilotEvent(
                clip_autopilot_id=lifecycle.id,
                previous_state=requested.previous_state.value,
                new_state=requested.new_state.value,
                event=requested.event.value,
                actor="system",
                reason="Mandatory readiness confirmed.",
                state_version=lifecycle.state_version,
                created_at=now,
                event_metadata=dict(event_metadata),
            )
        )

        db.flush()

        record = PublishingHandoff(
            id=handoff_id,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
            clip_autopilot_id=lifecycle.id,
            policy_id=policy.id,
            score_id=readiness.score_id,
            review_decision_id=provenance.review_decision_id,
            approval_event_id=provenance.approval_event_id,
            approval_origin=provenance.approval_origin,
            approved_at=provenance.approved_at,
            lifecycle_version=initial_version + 2,
            policy_snapshot={
                "policy_id": policy.id,
                "workspace_id": workspace_id,
                "version": policy.version,
                "configuration": dict(policy.configuration),
            },
            readiness_snapshot=snapshot,
            created_at=now,
        )

        db.add(record)

        db.flush()

        completed = validate_transition(
            current_state=lifecycle.state,
            event="handoff_completed",
            actor="system",
            context=replace(
                context,
                handoff_recorded=True,
            ),
        )

        lifecycle.state = completed.new_state.value

        lifecycle.state_version = initial_version + 2

        lifecycle.handoff_at = now

        db.add(
            AutopilotEvent(
                clip_autopilot_id=lifecycle.id,
                previous_state=completed.previous_state.value,
                new_state=completed.new_state.value,
                event=completed.event.value,
                actor="system",
                reason="Internal publishing handoff recorded.",
                state_version=lifecycle.state_version,
                created_at=now,
                event_metadata=dict(event_metadata),
            )
        )

        db.flush()

        verify_existing_handoff(
            db,
            record=record,
            lifecycle=lifecycle,
            clip=clip,
            workspace_id=workspace_id,
        )

        result = serialize_handoff(
            record,
            changed=True,
        )

        db.commit()

        return result

    except Exception:

        db.rollback()

        raise


def run_handoff_batch(factory, *, limit, dry_run=True, after=None, workspace_id=None):
    """Revisit approved clips, including approvals committed before a restart."""
    if type(limit) is not int or not 1 <= limit <= 1000 or type(dry_run) is not bool:
        raise AutopilotHandoffError("Invalid handoff batch settings.")

    query = (
        select(ClipAutopilot.id, AutopilotPolicy.workspace_id, ClipAutopilot.clip_asset_id)
        .join(AutopilotPolicy, AutopilotPolicy.id == ClipAutopilot.policy_id)
        .where(
            AutopilotPolicy.is_active.is_(True), active_policy_workspace(),
            ClipAutopilot.state == "approved",
            ClipAutopilot.human_hold_active.is_(False),
            ClipAutopilot.handoff_at.is_(None),
        )
        .order_by(ClipAutopilot.id)
        .limit(limit)
    )
    if workspace_id is not None:
        query = query.where(AutopilotPolicy.workspace_id == workspace_id)
    with factory() as db:
        if after is not None:
            query = query.where(ClipAutopilot.id > after)
        rows = db.execute(query).all()

    counts = dict(planned=0, queued=0, blocked=0, unchanged=0)
    for _, workspace_id, clip_id in rows:
        identity = dict(workspace_id=workspace_id, clip_asset_id=clip_id)
        with factory() as db:
            if dry_run:
                readiness = evaluate_database_readiness(db, **identity)
                counts["planned" if readiness.ready else "blocked"] += 1
                continue
            try:
                result = create_publishing_handoff(db, **identity)
            except AutopilotHandoffError:
                counts["blocked"] += 1
            else:
                counts["queued" if result["changed"] else "unchanged"] += 1

    # Advance past blocked rows so missing evidence cannot starve later clips.
    return dict(**counts, after=rows[-1][0] if len(rows) == limit else None,
                publishing_authorized=False)
