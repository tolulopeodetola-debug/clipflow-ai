from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON, text,
    String,
    UniqueConstraint,
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)

from app.db.base import Base


def utc_now():
    return datetime.now(timezone.utc)


class PublishingHandoff(Base):

    """
    Durable internal publishing handoff.

    One active handoff per clip asset. Withdrawals preserve provenance.

    This record does not authorize external publishing
    or represent a successful platform publication.
    """

    __tablename__ = "publishing_handoffs"

    __table_args__ = (
        Index("uq_active_handoff_clip", "clip_asset_id", unique=True,
              sqlite_where=text("withdrawn_at IS NULL"), postgresql_where=text("withdrawn_at IS NULL")),
        Index("uq_active_handoff_lifecycle", "clip_autopilot_id", unique=True,
              sqlite_where=text("withdrawn_at IS NULL"), postgresql_where=text("withdrawn_at IS NULL")),
        UniqueConstraint(
            "review_decision_id",
            name="uq_publishing_handoff_review",
        ),
        UniqueConstraint(
            "approval_event_id",
            name="uq_publishing_handoff_approval_event",
        ),
        CheckConstraint(
            "approval_origin IN ('human', 'automation')",
            name="ck_publishing_handoff_approval_origin",
        ),
        CheckConstraint(
            "lifecycle_version >= 2",
            name="ck_publishing_handoff_lifecycle_version",
        ),
        CheckConstraint(
            "created_at >= approved_at",
            name="ck_publishing_handoff_timestamp_order",
        ),
        Index(
            "ix_publishing_handoff_workspace_created",
            "workspace_id",
            "created_at",
        ),
        Index(
            "ix_publishing_handoff_policy_created",
            "policy_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "workspaces.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    clip_asset_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "clip_assets.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    clip_autopilot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "clip_autopilots.id",
            ondelete="RESTRICT",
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

    score_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "clip_scores.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    review_decision_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "review_decisions.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    approval_event_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "autopilot_events.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    approval_origin: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    lifecycle_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    policy_snapshot: Mapped[dict] = mapped_column(
        JSON(none_as_null=True),
        nullable=False,
    )

    readiness_snapshot: Mapped[dict] = mapped_column(
        JSON(none_as_null=True),
        nullable=False,
    )

    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
