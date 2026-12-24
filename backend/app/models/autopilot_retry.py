from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    String,
    Integer,
    DateTime,
    Text,
    ForeignKey,
    CheckConstraint,
    UniqueConstraint,
    Index,
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column,
)

from app.db.base import Base


class AutopilotRetry(Base):

    __tablename__ = "autopilot_retries"

    __table_args__ = (
        UniqueConstraint(
            "clip_asset_id",
            "policy_id",
            "action",
            name="uq_autopilot_retry_identity",
        ),
        CheckConstraint(
            "action IN ('enroll', 'automatic_approve')",
            name="ck_autopilot_retry_action",
        ),
        CheckConstraint(
            "last_outcome IN ('blocked', 'failed')",
            name="ck_autopilot_retry_outcome",
        ),
        CheckConstraint(
            "consecutive_failures >= 1",
            name="ck_autopilot_retry_failures",
        ),
        CheckConstraint(
            "next_retry_at > last_attempted_at",
            name="ck_autopilot_retry_timestamp_order",
        ),
        CheckConstraint(
            "length(last_error) <= 1000",
            name="ck_autopilot_retry_error_length",
        ),
        Index(
            "ix_autopilot_retry_next_retry_at",
            "next_retry_at",
        ),
        Index(
            "ix_autopilot_retry_policy_action",
            "policy_id",
            "action",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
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
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    action: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    last_outcome: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    consecutive_failures: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )

    last_attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    last_error: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
