import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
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
)


def utc_now():
    return datetime.now(timezone.utc)


class ClipAutopilot(Base):

    __tablename__ = "clip_autopilots"

    __table_args__ = (
        UniqueConstraint(
            "clip_asset_id",
            name="uq_clip_autopilot_clip_asset",
        ),
        CheckConstraint(
            "state IN ("
            "'awaiting_eligibility', "
            "'blocked', "
            "'pending_review', "
            "'held', "
            "'rejected', "
            "'approved', "
            "'handoff_pending', "
            "'queued'"
            ")",
            name="ck_clip_autopilot_state",
        ),
        CheckConstraint(
            "state_version >= 1",
            name="ck_clip_autopilot_state_version",
        ),
        CheckConstraint(
            "review_duration_minutes IS NULL OR "
            "review_duration_minutes BETWEEN 1 AND 180",
            name="ck_clip_autopilot_review_duration",
        ),
        CheckConstraint(
            "("
            "review_started_at IS NULL AND "
            "review_deadline_at IS NULL AND "
            "review_duration_minutes IS NULL"
            ") OR ("
            "review_started_at IS NOT NULL AND "
            "review_deadline_at IS NOT NULL AND "
            "review_duration_minutes IS NOT NULL"
            ")",
            name="ck_clip_autopilot_review_window",
        ),
        CheckConstraint(
            "review_deadline_at IS NULL OR "
            "review_deadline_at > review_started_at",
            name="ck_clip_autopilot_deadline_order",
        ),
        CheckConstraint(
            "approval_origin IS NULL OR "
            "approval_origin IN ('human', 'automation')",
            name="ck_clip_autopilot_approval_origin",
        ),
        CheckConstraint(
            "("
            "approval_origin IS NULL AND "
            "approved_at IS NULL"
            ") OR ("
            "approval_origin IS NOT NULL AND "
            "approved_at IS NOT NULL"
            ")",
            name="ck_clip_autopilot_approval_pair",
        ),
        CheckConstraint(
            "state NOT IN "
            "('approved', 'handoff_pending', 'queued') "
            "OR approved_at IS NOT NULL",
            name="ck_clip_autopilot_approved_state",
        ),
        CheckConstraint(
            "state != 'pending_review' OR "
            "("
            "score_id IS NOT NULL AND "
            "review_deadline_at IS NOT NULL"
            ")",
            name="ck_clip_autopilot_pending_review",
        ),
        CheckConstraint(
            "("
            "state = 'held' AND "
            "human_hold_active = true AND "
            "held_at IS NOT NULL"
            ") OR ("
            "state != 'held' AND "
            "human_hold_active = false"
            ")",
            name="ck_clip_autopilot_hold_state",
        ),
        CheckConstraint(
            "("
            "state = 'queued' AND "
            "handoff_at IS NOT NULL"
            ") OR ("
            "state != 'queued' AND "
            "handoff_at IS NULL"
            ")",
            name="ck_clip_autopilot_handoff_state",
        ),
        Index(
            "ix_clip_autopilot_state_deadline",
            "state",
            "review_deadline_at",
        ),
        Index(
            "ix_clip_autopilot_policy_state",
            "policy_id",
            "state",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    clip_asset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "clip_assets.id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    policy_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "autopilot_policies.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    score_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "clip_scores.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    state: Mapped[str] = mapped_column(
        String(30),
        default=AutopilotState.AWAITING_ELIGIBILITY.value,
        nullable=False,
    )

    review_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    review_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    review_duration_minutes: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    human_hold_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    hold_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    held_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    approval_origin: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
    )

    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    blockers: Mapped[list] = mapped_column(
        JSON(none_as_null=True),
        default=list,
        nullable=False,
    )

    handoff_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    state_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    @validates("blockers")
    def validate_blockers_null(self, key, value):

        if value is None:
            return null()

        return value
