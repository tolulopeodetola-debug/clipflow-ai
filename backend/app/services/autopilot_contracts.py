from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from types import MappingProxyType

from app.services.autopilot_config import (
    MAXIMUM_ALLOWED_REVIEW_MINUTES,
)


AUTOPILOT_CONTRACT_VERSION = "1.0"


class AutopilotContractError(ValueError):
    """Invalid autopilot state or transition."""


class AutopilotState(StrEnum):
    AWAITING_ELIGIBILITY = "awaiting_eligibility"
    BLOCKED = "blocked"
    PENDING_REVIEW = "pending_review"
    HELD = "held"
    REJECTED = "rejected"
    APPROVED = "approved"
    HANDOFF_PENDING = "handoff_pending"
    QUEUED = "queued"


class TransitionActor(StrEnum):
    HUMAN = "human"
    AUTOMATION = "automation"
    SYSTEM = "system"


class ApprovalOrigin(StrEnum):
    HUMAN = "human"
    AUTOMATION = "automation"


class TransitionEvent(StrEnum):
    ELIGIBILITY_PASSED = "eligibility_passed"
    ELIGIBILITY_FAILED = "eligibility_failed"
    REEVALUATE = "reevaluate"
    HUMAN_HOLD = "human_hold"
    HUMAN_RELEASE = "human_release"
    HUMAN_RELEASE_APPROVED = "human_release_approved"
    HUMAN_REJECT = "human_reject"
    HUMAN_REOPEN = "human_reopen"
    HUMAN_APPROVE = "human_approve"
    AUTOMATIC_APPROVE = "automatic_approve"
    REQUEST_HANDOFF = "request_handoff"
    HANDOFF_COMPLETED = "handoff_completed"
    HANDOFF_CANCELLED = "handoff_cancelled"


S = AutopilotState
A = TransitionActor
E = TransitionEvent


TRANSITION_RULES = MappingProxyType({
    E.ELIGIBILITY_PASSED: (
        A.SYSTEM,
        frozenset({
            S.AWAITING_ELIGIBILITY,
            S.BLOCKED,
        }),
        S.PENDING_REVIEW,
    ),
    E.ELIGIBILITY_FAILED: (
        A.SYSTEM,
        frozenset({
            S.AWAITING_ELIGIBILITY,
            S.PENDING_REVIEW,
            S.BLOCKED,
        }),
        S.BLOCKED,
    ),
    E.REEVALUATE: (
        A.SYSTEM,
        frozenset({
            S.BLOCKED,
        }),
        S.AWAITING_ELIGIBILITY,
    ),
    E.HUMAN_HOLD: (
        A.HUMAN,
        frozenset({
            S.AWAITING_ELIGIBILITY,
            S.BLOCKED,
            S.PENDING_REVIEW,
            S.APPROVED,
            S.HANDOFF_PENDING,
        }),
        S.HELD,
    ),
    E.HUMAN_RELEASE: (
        A.HUMAN,
        frozenset({
            S.HELD,
        }),
        S.AWAITING_ELIGIBILITY,
    ),
    E.HUMAN_RELEASE_APPROVED: (
        A.HUMAN,
        frozenset({
            S.HELD,
        }),
        S.APPROVED,
    ),
    E.HUMAN_REJECT: (
        A.HUMAN,
        frozenset({
            S.AWAITING_ELIGIBILITY,
            S.BLOCKED,
            S.PENDING_REVIEW,
            S.HELD,
        }),
        S.REJECTED,
    ),
    E.HUMAN_REOPEN: (
        A.HUMAN,
        frozenset({
            S.REJECTED,
            S.APPROVED,
            S.HANDOFF_PENDING,
        }),
        S.AWAITING_ELIGIBILITY,
    ),
    E.HUMAN_APPROVE: (
        A.HUMAN,
        frozenset({
            S.AWAITING_ELIGIBILITY,
            S.BLOCKED,
            S.PENDING_REVIEW,
        }),
        S.APPROVED,
    ),
    E.AUTOMATIC_APPROVE: (
        A.AUTOMATION,
        frozenset({
            S.PENDING_REVIEW,
        }),
        S.APPROVED,
    ),
    E.REQUEST_HANDOFF: (
        A.SYSTEM,
        frozenset({
            S.APPROVED,
        }),
        S.HANDOFF_PENDING,
    ),
    E.HANDOFF_COMPLETED: (
        A.SYSTEM,
        frozenset({
            S.HANDOFF_PENDING,
            S.QUEUED,
        }),
        S.QUEUED,
    ),
    E.HANDOFF_CANCELLED: (
        A.SYSTEM,
        frozenset({
            S.HANDOFF_PENDING,
        }),
        S.APPROVED,
    ),
})


def normalize_enum(enum_type, value, label):
    if not isinstance(value, str):
        raise AutopilotContractError(
            f"Invalid {label}."
        )

    try:
        return enum_type(value)
    except (ValueError, TypeError):
        raise AutopilotContractError(
            f"Invalid {label}."
        ) from None


def normalize_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise AutopilotContractError(
            "Expected a datetime value."
        )

    if value.tzinfo is None or value.utcoffset() is None:
        raise AutopilotContractError(
            "Datetime must be timezone-aware."
        )

    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ReviewWindow:
    started_at: datetime
    deadline_at: datetime
    duration_minutes: int

    def __post_init__(self):
        started = normalize_utc(self.started_at)
        deadline = normalize_utc(self.deadline_at)

        if type(self.duration_minutes) is not int:
            raise AutopilotContractError(
                "Review duration must be an integer."
            )

        if not (
            1 <= self.duration_minutes
            <= MAXIMUM_ALLOWED_REVIEW_MINUTES
        ):
            raise AutopilotContractError(
                "Review duration exceeds permitted bounds."
            )

        expected = started + timedelta(
            minutes=self.duration_minutes
        )

        if deadline != expected:
            raise AutopilotContractError(
                "Review deadline does not match duration."
            )

        object.__setattr__(
            self, "started_at", started
        )

        object.__setattr__(
            self, "deadline_at", deadline
        )

    def is_due(self, now: datetime) -> bool:
        return normalize_utc(now) >= self.deadline_at

    def to_dict(self) -> dict:
        return {
            "started_at": self.started_at.isoformat(),
            "deadline_at": self.deadline_at.isoformat(),
            "duration_minutes": self.duration_minutes,
        }


def create_review_window(
    *,
    started_at: datetime,
    duration_minutes: int,
) -> ReviewWindow:

    started = normalize_utc(started_at)

    if type(duration_minutes) is not int:
        raise AutopilotContractError(
            "Review duration must be an integer."
        )

    if not (
        1 <= duration_minutes
        <= MAXIMUM_ALLOWED_REVIEW_MINUTES
    ):
        raise AutopilotContractError(
            "Review duration exceeds permitted bounds."
        )

    return ReviewWindow(
        started_at=started,
        deadline_at=started + timedelta(
            minutes=duration_minutes
        ),
        duration_minutes=duration_minutes,
    )


@dataclass(frozen=True)
class TransitionContext:
    eligibility_confirmed: bool = False

    autopilot_enabled: bool = False

    automatic_approval_enabled: bool = False

    human_review_required: bool = True

    automatic_queue_handoff_enabled: bool = False

    mandatory_readiness_confirmed: bool = False

    handoff_recorded: bool = False

    human_hold_active: bool = False

    review_status: str = "pending_review"

    existing_approval_confirmed: bool = False

    review_window: ReviewWindow | None = None

    now: datetime | None = None

    def __post_init__(self):
        for name in (
            "eligibility_confirmed",
            "autopilot_enabled",
            "automatic_approval_enabled",
            "human_review_required",
            "automatic_queue_handoff_enabled",
            "mandatory_readiness_confirmed",
            "handoff_recorded",
            "human_hold_active",
            "existing_approval_confirmed",
        ):
            if type(getattr(self, name)) is not bool:
                raise AutopilotContractError(
                    f"{name} must be a boolean."
                )

        if self.review_status not in (
            "not_ready",
            "pending_review",
            "approved",
            "rejected",
        ):
            raise AutopilotContractError(
                "Invalid clip review status."
            )

        if (
            self.review_window is not None
            and not isinstance(
                self.review_window,
                ReviewWindow,
            )
        ):
            raise AutopilotContractError(
                "Invalid review window."
            )

        if self.now is not None:
            object.__setattr__(
                self,
                "now",
                normalize_utc(self.now),
            )


@dataclass(frozen=True)
class TransitionResult:
    previous_state: AutopilotState
    new_state: AutopilotState
    event: TransitionEvent
    actor: TransitionActor
    changed: bool
    approval_origin: ApprovalOrigin | None = None

    def to_dict(self) -> dict:
        return {
            "schema_version": AUTOPILOT_CONTRACT_VERSION,
            "previous_state": self.previous_state.value,
            "new_state": self.new_state.value,
            "event": self.event.value,
            "actor": self.actor.value,
            "changed": self.changed,
            "approval_origin": (
                self.approval_origin.value
                if self.approval_origin is not None
                else None
            ),
        }


def validate_transition(
    *,
    current_state: AutopilotState | str,
    event: TransitionEvent | str,
    actor: TransitionActor | str,
    context: TransitionContext | None = None,
) -> TransitionResult:

    state = normalize_enum(
        AutopilotState,
        current_state,
        "autopilot state",
    )

    event = normalize_enum(
        TransitionEvent,
        event,
        "transition event",
    )

    actor = normalize_enum(
        TransitionActor,
        actor,
        "transition actor",
    )

    if context is None:
        context = TransitionContext()

    if not isinstance(context, TransitionContext):
        raise AutopilotContractError(
            "Invalid transition context."
        )

    expected_actor, allowed_states, target = (
        TRANSITION_RULES[event]
    )

    if actor != expected_actor:
        raise AutopilotContractError(
            "Actor is not authorized for this event."
        )

    if state not in allowed_states:
        raise AutopilotContractError(
            f"Event {event.value} is not permitted "
            f"from state {state.value}."
        )

    origin = None

    if event == E.ELIGIBILITY_PASSED:
        if not context.eligibility_confirmed:
            raise AutopilotContractError(
                "Fresh eligibility confirmation required."
            )

        if context.review_status != "pending_review":
            raise AutopilotContractError(
                "Clip is not pending human review."
            )

        if context.human_hold_active:
            raise AutopilotContractError(
                "Clip is manually held."
            )

    if event == E.HUMAN_APPROVE:
        if context.review_status != "pending_review":
            raise AutopilotContractError(
                "Clip cannot be approved from "
                "its current review status."
            )

        if context.human_hold_active:
            raise AutopilotContractError(
                "Release the manual hold first."
            )

        origin = ApprovalOrigin.HUMAN

    if event == E.HUMAN_REJECT:
        if context.review_status != "pending_review":
            raise AutopilotContractError(
                "Clip cannot be rejected from "
                "its current review status."
            )

    if event == E.HUMAN_REOPEN:
        if context.review_status not in (
            "approved",
            "rejected",
        ):
            raise AutopilotContractError(
                "Clip is not in a reopenable status."
            )

        if context.handoff_recorded:
            raise AutopilotContractError(
                "Recorded handoff requires reconciliation."
            )

    if event == E.HUMAN_HOLD:
        if context.handoff_recorded:
            raise AutopilotContractError(
                "Recorded handoff requires reconciliation."
            )

    if event == E.HUMAN_RELEASE:
        if not context.human_hold_active:
            raise AutopilotContractError(
                "No active manual hold."
            )

        if context.review_status not in (
            "pending_review",
            "approved",
        ):
            raise AutopilotContractError(
                "Review status prevents hold release."
            )

    if event == E.HUMAN_RELEASE_APPROVED:

        checks = (
            context.human_hold_active,
            context.review_status == "approved",
            context.existing_approval_confirmed,
            not context.handoff_recorded,
        )

        if not all(checks):
            raise AutopilotContractError(
                "Approved hold restoration requirements not met."
            )

    if event == E.AUTOMATIC_APPROVE:
        checks = (
            context.autopilot_enabled,
            context.automatic_approval_enabled,
            not context.human_review_required,
            context.eligibility_confirmed,
            not context.human_hold_active,
            not context.handoff_recorded,
            context.review_status == "pending_review",
        )

        if not all(checks):
            raise AutopilotContractError(
                "Automatic approval requirements not met."
            )

        if (
            context.review_window is None
            or context.now is None
        ):
            raise AutopilotContractError(
                "Review window and current time required."
            )

        if not context.review_window.is_due(
            context.now
        ):
            raise AutopilotContractError(
                "Review deadline has not elapsed."
            )

        origin = ApprovalOrigin.AUTOMATION

    if event == E.REQUEST_HANDOFF:
        checks = (
            context.autopilot_enabled,
            context.automatic_queue_handoff_enabled,
            context.eligibility_confirmed,
            context.mandatory_readiness_confirmed,
            context.review_status == "approved",
            not context.human_hold_active,
            not context.handoff_recorded,
        )

        if not all(checks):
            raise AutopilotContractError(
                "Publishing handoff requirements not met."
            )

    if event == E.HANDOFF_COMPLETED:
        if not context.handoff_recorded:
            raise AutopilotContractError(
                "Persistent handoff record required."
            )

        if state != S.QUEUED:
            checks = (
                context.autopilot_enabled,
                context.automatic_queue_handoff_enabled,
                context.eligibility_confirmed,
                context.mandatory_readiness_confirmed,
                context.review_status == "approved",
                not context.human_hold_active,
            )

            if not all(checks):
                raise AutopilotContractError(
                    "Handoff completion requirements "
                    "not met."
                )

    if event == E.HANDOFF_CANCELLED:
        if context.handoff_recorded:
            raise AutopilotContractError(
                "Recorded handoff cannot be cancelled "
                "through this transition."
            )

        if context.review_status != "approved":
            raise AutopilotContractError(
                "Clip is no longer approved."
            )

    return TransitionResult(
        previous_state=state,
        new_state=target,
        event=event,
        actor=actor,
        changed=state != target,
        approval_origin=origin,
    )
