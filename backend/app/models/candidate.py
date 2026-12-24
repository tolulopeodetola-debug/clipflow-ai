import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utc_now():
    return datetime.now(timezone.utc)


class Candidate(Base):

    __tablename__ = "candidates"

    __table_args__ = (
        UniqueConstraint(
            "processing_job_id",
            "attempt_number",
            "source_candidate_id",
            name="uq_candidate_job_attempt_source",
        ),
        CheckConstraint(
            "start_seconds >= 0",
            name="ck_candidate_start",
        ),
        CheckConstraint(
            "end_seconds > start_seconds",
            name="ck_candidate_end",
        ),
        CheckConstraint(
            "engagement_score >= 1 "
            "AND engagement_score <= 100",
            name="ck_candidate_score",
        ),
        CheckConstraint(
            "attempt_number >= 1",
            name="ck_candidate_attempt",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    processing_job_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "processing_jobs.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    source_candidate_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    start_seconds: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    end_seconds: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )

    hook: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    engagement_score: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        index=True,
    )

    duration_profile: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
