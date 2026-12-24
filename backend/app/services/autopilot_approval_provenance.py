from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import (
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.clip_library_service import clip_query


class ApprovalProvenanceError(ValueError):
    """Persisted approval evidence is invalid."""


@dataclass(frozen=True)
class ApprovalProvenance:

    workspace_id: str
    clip_asset_id: str
    lifecycle_id: str
    policy_id: str
    review_decision_id: str
    approval_event_id: str
    approval_origin: str
    approved_at: datetime
    approval_event_version: int
    lifecycle_version: int

    def to_dict(self):

        result = asdict(self)

        result["approved_at"] = (
            self.approved_at.isoformat()
        )

        result["schema_version"] = "1.0"
        result["publishing_authorized"] = False

        return result


def normalize_timestamp(value):

    if not isinstance(value, datetime):

        raise ApprovalProvenanceError(
            "Approval timestamp is missing or invalid."
        )

    if value.tzinfo is None:

        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def require(condition, message):

    if not condition:

        raise ApprovalProvenanceError(message)


def verify_approval_provenance(
    db,
    *,
    workspace_id,
    clip_asset_id,
    allow_held=False,
):

    require(
        type(allow_held) is bool,
        "Invalid held-state verification option.",
    )

    with db.no_autoflush:

        from app.models import ClipAsset

        row = db.execute(
            clip_query().where(
                ClipAsset.id == clip_asset_id
            )
        ).one_or_none()

        require(
            row is not None,
            "Clip asset not found.",
        )

        clip, candidate, job, video = row

        require(
            video.workspace_id == workspace_id,
            "Clip workspace mismatch.",
        )

        require(
            clip.review_status == "approved",
            "Clip review is not approved.",
        )

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        require(
            lifecycle is not None,
            "Approval lifecycle is missing.",
        )

        allowed_states = {"approved"}

        if allow_held:

            allowed_states.add("held")

        require(
            lifecycle.state in allowed_states,
            "Lifecycle is not in an approved state.",
        )

        require(
            lifecycle.human_hold_active
            == (lifecycle.state == "held"),
            "Lifecycle hold state is inconsistent.",
        )

        require(
            lifecycle.handoff_at is None,
            "Publishing handoff is already recorded.",
        )

        policy = db.get(
            AutopilotPolicy,
            lifecycle.policy_id,
        )

        require(
            policy is not None
            and policy.workspace_id == workspace_id,
            "Approval policy workspace mismatch.",
        )

        origin = lifecycle.approval_origin

        expected_event = {
            "human": "human_approve",
            "automation": "automatic_approve",
        }.get(origin)

        require(
            expected_event is not None,
            "Approval origin is invalid.",
        )

        approved_at = normalize_timestamp(
            lifecycle.approved_at
        )

        events = db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == lifecycle.id
            )
            .order_by(
                AutopilotEvent.state_version.asc()
            )
        ).all()

        require(
            bool(events),
            "Approval audit history is missing.",
        )

        require(
            [event.state_version for event in events]
            == list(
                range(2, lifecycle.state_version + 1)
            ),
            "Lifecycle audit versions are inconsistent.",
        )

        for previous, current in zip(
            events,
            events[1:],
        ):

            require(
                previous.new_state
                == current.previous_state,
                "Lifecycle audit history is discontinuous.",
            )

        require(
            events[-1].new_state == lifecycle.state,
            "Latest audit state does not match lifecycle.",
        )

        approval_events = [
            event for event in events
            if event.event in {
                "human_approve",
                "automatic_approve",
            }
        ]

        require(
            bool(approval_events),
            "Original approval event is missing.",
        )

        approval = approval_events[-1]

        require(
            approval.event == expected_event
            and approval.actor == origin
            and approval.new_state == "approved",
            "Approval event origin is inconsistent.",
        )

        require(
            normalize_timestamp(approval.created_at)
            == approved_at,
            "Approval event timestamp mismatch.",
        )

        metadata = approval.event_metadata

        require(
            isinstance(metadata, dict),
            "Approval event metadata is invalid.",
        )

        require(
            metadata.get("policy_id")
            == lifecycle.policy_id,
            "Approval event policy mismatch.",
        )

        if origin == "human":

            require(
                metadata.get("workspace_id")
                == workspace_id,
                "Approval event workspace mismatch.",
            )

        elif "workspace_id" in metadata:

            require(
                metadata["workspace_id"] == workspace_id,
                "Approval event workspace mismatch.",
            )

        review_id = metadata.get(
            "review_decision_id"
        )

        require(
            isinstance(review_id, str)
            and bool(review_id.strip()),
            "Exact approval review linkage is missing.",
        )

        review = db.get(
            ReviewDecision,
            review_id,
        )

        require(
            review is not None,
            "Linked approval review does not exist.",
        )

        require(
            review.clip_asset_id == clip_asset_id
            and review.decision == "approved"
            and review.previous_status == "pending_review"
            and review.reviewer_type == origin,
            "Linked approval review is inconsistent.",
        )

        require(
            normalize_timestamp(review.created_at)
            == approved_at,
            "Approval review timestamp mismatch.",
        )

        if origin == "automation":

            require(
                review.reviewer_identifier
                == "clipflow-autopilot",
                "Automation reviewer identity mismatch.",
            )

        latest_review = db.scalars(
            select(ReviewDecision)
            .where(
                ReviewDecision.clip_asset_id
                == clip_asset_id
            )
            .order_by(
                ReviewDecision.created_at.desc(),
                ReviewDecision.id.desc(),
            )
            .limit(1)
        ).first()

        require(
            latest_review is not None
            and latest_review.id == review.id,
            "Linked approval review is no longer current.",
        )

        subsequent_events = [
            event for event in events
            if event.state_version
            > approval.state_version
        ]

        for event in subsequent_events:

            require(
                event.event in {
                    "human_hold",
                    "human_release_approved",
                },
                "Approval was superseded by a later event.",
            )

        return ApprovalProvenance(
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
            lifecycle_id=lifecycle.id,
            policy_id=lifecycle.policy_id,
            review_decision_id=review.id,
            approval_event_id=approval.id,
            approval_origin=origin,
            approved_at=approved_at,
            approval_event_version=approval.state_version,
            lifecycle_version=lifecycle.state_version,
        )
