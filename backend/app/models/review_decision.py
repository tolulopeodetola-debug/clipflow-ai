import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utc_now():
    return datetime.now(timezone.utc)


class ReviewDecision(Base):

    __tablename__ = "review_decisions"

    __table_args__ = (
        CheckConstraint(
            "decision IN "
            "('approved', 'rejected', 'reopened')",
            name="ck_review_decision",
        ),
        CheckConstraint(
            "reviewer_type IN "
            "('human', 'automation')",
            name="ck_review_reviewer_type",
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
        index=True,
    )

    decision: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    previous_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    reviewer_type: Mapped[str] = mapped_column(
        String(30),
        default="human",
        nullable=False,
    )

    reviewer_identifier: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )
