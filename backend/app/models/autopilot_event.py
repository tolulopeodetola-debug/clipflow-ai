import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    null,
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column,
    validates,
)

from app.db.base import Base

from app.services.autopilot_contracts import (
    AutopilotState,
    TransitionActor,
    TransitionEvent,
    TRANSITION_RULES,
)


def utc_now():
    return datetime.now(timezone.utc)


def enum_values_sql(enum_type):

    return ", ".join(
        f"'{member.value}'"
        for member in enum_type
    )


def transition_rules_sql():

    clauses = []

    for event, rule in TRANSITION_RULES.items():

        actor, allowed_states, target = rule

        previous_states = ", ".join(
            f"'{state.value}'"
            for state in sorted(
                allowed_states,
                key=lambda item: item.value,
            )
        )

        clauses.append(
            "("
            f"event = '{event.value}' AND "
            f"actor = '{actor.value}' AND "
            f"previous_state IN ({previous_states}) AND "
            f"new_state = '{target.value}'"
            ")"
        )

    # The withdrawal service validates all plans and receipts under the queue lock.
    clauses.append("(event = 'human_reopen' AND actor = 'human' AND previous_state = 'queued' "
                   "AND new_state = 'awaiting_eligibility')")
    return " OR ".join(clauses)


class AutopilotEvent(Base):

    __tablename__ = "autopilot_events"

    __table_args__ = (
        UniqueConstraint(
            "clip_autopilot_id",
            "state_version",
            name="uq_autopilot_event_lifecycle_version",
        ),
        CheckConstraint(
            "state_version >= 2",
            name="ck_autopilot_event_state_version",
        ),
        CheckConstraint(
            f"previous_state IN "
            f"({enum_values_sql(AutopilotState)})",
            name="ck_autopilot_event_previous_state",
        ),
        CheckConstraint(
            f"new_state IN "
            f"({enum_values_sql(AutopilotState)})",
            name="ck_autopilot_event_new_state",
        ),
        CheckConstraint(
            f"actor IN "
            f"({enum_values_sql(TransitionActor)})",
            name="ck_autopilot_event_actor",
        ),
        CheckConstraint(
            f"event IN "
            f"({enum_values_sql(TransitionEvent)})",
            name="ck_autopilot_event_event",
        ),
        CheckConstraint(
            "previous_state != new_state",
            name="ck_autopilot_event_state_changed",
        ),
        CheckConstraint(
            transition_rules_sql(),
            name="ck_autopilot_event_transition",
        ),
        Index(
            "ix_autopilot_event_lifecycle_created",
            "clip_autopilot_id",
            "created_at",
        ),
        Index(
            "ix_autopilot_event_type_created",
            "event",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    clip_autopilot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "clip_autopilots.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    previous_state: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    new_state: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    event: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    actor: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    event_metadata: Mapped[dict] = mapped_column(
        JSON(none_as_null=True),
        default=dict,
        nullable=False,
    )

    state_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    @validates("event_metadata")
    def validate_event_metadata_null(
        self,
        key,
        value,
    ):

        if value is None:
            return null()

        return value
