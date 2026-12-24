from datetime import datetime, timezone

from sqlalchemy import select

from app.models import (
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.models import AutopilotEvent as AutopilotEventRecord

from app.services.autopilot_contracts import (
    AutopilotContractError,
    TransitionContext,
    validate_transition,
)


class AutopilotHumanInterventionError(ValueError):
    """Invalid human intervention operation."""


HUMAN_EVENTS = {
    "approve": "human_approve",
    "reject": "human_reject",
    "reopen": "human_reopen",
    "hold": "human_hold",
    "release": "human_release",
}


def normalize_reason(reason):

    if reason is None:
        return None

    if not isinstance(reason, str):
        raise AutopilotHumanInterventionError(
            "Intervention reason must be a string."
        )

    reason = reason.strip() or None

    if reason and len(reason) > 2000:
        raise AutopilotHumanInterventionError(
            "Intervention reason is too long."
        )

    return reason


def serialize_human_intervention(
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
        "human_hold_active": lifecycle.human_hold_active,
        "hold_reason": lifecycle.hold_reason,
        "approval_origin": lifecycle.approval_origin,
        "changed": changed,
        "automatic_approval_authorized": False,
        "publishing_authorized": False,
    }


def apply_human_lifecycle_transition(
    db,
    *,
    workspace_id,
    clip,
    action,
    reason=None,
    review_decision_id=None,
):

    """
    Apply a human intervention inside the caller's
    existing write transaction.

    The caller owns commit and rollback.

    This function does not modify ClipAsset.review_status,
    create ReviewDecision records, or publish content.
    """

    if not db.in_transaction():
        raise AutopilotHumanInterventionError(
            "An existing write transaction is required."
        )

    if action not in HUMAN_EVENTS:
        raise AutopilotHumanInterventionError(
            "Invalid human intervention action."
        )

    reason = normalize_reason(reason)

    lifecycle = db.scalars(
        select(ClipAutopilot).where(
            ClipAutopilot.clip_asset_id == clip.id
        )
    ).one_or_none()

    if lifecycle is None:

        if action in {
            "approve",
            "reject",
            "reopen",
        }:

            # Preserve manual review compatibility
            # for clips not enrolled in autopilot.
            return None

        raise AutopilotHumanInterventionError(
            "Clip has no autopilot lifecycle."
        )

    policy = db.get(
        AutopilotPolicy,
        lifecycle.policy_id,
    )

    if (
        policy is None
        or policy.workspace_id != workspace_id
    ):
        raise AutopilotHumanInterventionError(
            "Autopilot lifecycle workspace mismatch."
        )

    if (
        lifecycle.handoff_at is not None
        or lifecycle.state == "queued"
    ):
        raise AutopilotHumanInterventionError(
            "Recorded handoff requires reconciliation."
        )

    if (
        action == "hold"
        and lifecycle.state == "held"
        and lifecycle.human_hold_active
    ):

        return serialize_human_intervention(
            lifecycle,
            changed=False,
        )

    now = datetime.now(timezone.utc)

    if review_decision_id is not None:

        expected_decision = {
            "approve": "approved",
            "reject": "rejected",
            "reopen": "reopened",
        }.get(action)

        linked_review = db.get(
            ReviewDecision,
            review_decision_id,
        )

        if (
            expected_decision is None
            or linked_review is None
            or linked_review.clip_asset_id != clip.id
            or linked_review.decision != expected_decision
            or linked_review.reviewer_type != "human"
            or linked_review.previous_status != clip.review_status
            or linked_review.reason != reason
            or linked_review.created_at is None
        ):
            raise AutopilotHumanInterventionError(
                "Linked review decision is inconsistent."
            )

        now = linked_review.created_at

        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        else:
            now = now.astimezone(timezone.utc)

    previous_review_status = clip.review_status

    previous_deadline = lifecycle.review_deadline_at

    previous_approval_origin = (
        lifecycle.approval_origin
    )

    restoring_approval = (
        action == "release"
        and previous_review_status == "approved"
    )

    approval_confirmed = False

    if restoring_approval:

        from app.services.autopilot_approval_provenance import (
            ApprovalProvenanceError,
            verify_approval_provenance,
        )

        try:

            provenance = verify_approval_provenance(
                db,
                workspace_id=workspace_id,
                clip_asset_id=clip.id,
                allow_held=True,
            )

            if (
                provenance.lifecycle_id != lifecycle.id
                or provenance.policy_id != lifecycle.policy_id
                or provenance.lifecycle_version
                    != lifecycle.state_version
            ):
                raise ApprovalProvenanceError(
                    "Approval lifecycle identity mismatch."
                )

            approval_confirmed = True

        except ApprovalProvenanceError as exc:

            raise AutopilotHumanInterventionError(
                "Persisted approval evidence is missing "
                "or inconsistent."
            ) from exc

    try:

        transition = validate_transition(
            current_state=lifecycle.state,
            event=(
                "human_release_approved"
                if restoring_approval
                else HUMAN_EVENTS[action]
            ),
            actor="human",
            context=TransitionContext(
                review_status=previous_review_status,
                human_hold_active=(
                    lifecycle.human_hold_active
                ),
                handoff_recorded=False,
                existing_approval_confirmed=(
                    approval_confirmed
                ),
                now=now,
            ),
        )

    except AutopilotContractError as exc:

        raise AutopilotHumanInterventionError(
            str(exc)
        ) from exc

    lifecycle.state = transition.new_state.value

    lifecycle.state_version += 1

    lifecycle.updated_at = now

    if action == "hold":

        lifecycle.human_hold_active = True

        lifecycle.hold_reason = reason

        lifecycle.held_at = now

    elif action == "release":

        lifecycle.human_hold_active = False

        lifecycle.hold_reason = None

        lifecycle.held_at = None

    elif action == "approve":

        lifecycle.approval_origin = "human"

        lifecycle.approved_at = now

        lifecycle.blockers = []

    elif action == "reject":

        lifecycle.human_hold_active = False

        lifecycle.hold_reason = None

        lifecycle.held_at = None

        lifecycle.approval_origin = None

        lifecycle.approved_at = None

        lifecycle.blockers = [
            "human_rejected"
        ]

    elif action == "reopen":

        lifecycle.human_hold_active = False

        lifecycle.hold_reason = None

        lifecycle.held_at = None

        lifecycle.approval_origin = None

        lifecycle.approved_at = None

        lifecycle.blockers = []

    if (action in {"release", "reopen"}) and not restoring_approval:

        lifecycle.review_started_at = None

        lifecycle.review_deadline_at = None

        lifecycle.review_duration_minutes = None

        lifecycle.blockers = []

        # Fresh eligibility and enrollment must occur
        # before another automatic review window.

    event = AutopilotEvent(
        clip_autopilot_id=lifecycle.id,
        previous_state=transition.previous_state.value,
        new_state=transition.new_state.value,
        event=transition.event.value,
        actor="human",
        reason=reason,
        state_version=lifecycle.state_version,
        created_at=now,
        event_metadata={
            "action": action,
            "review_decision_id": review_decision_id,
            "workspace_id": workspace_id,
            "policy_id": lifecycle.policy_id,
            "score_id": lifecycle.score_id,
            "previous_review_status": (
                previous_review_status
            ),
            "previous_approval_origin": (
                previous_approval_origin
            ),
            "previous_review_deadline_at": (
                previous_deadline.isoformat()
                if previous_deadline is not None
                else None
            ),
            "human_hold_active": (
                lifecycle.human_hold_active
            ),
        },
    )

    db.add(event)

    db.flush()

    return serialize_human_intervention(
        lifecycle,
        changed=True,
    )
