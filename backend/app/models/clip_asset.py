import uuid

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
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


class ClipAsset(Base):

    __tablename__ = "clip_assets"

    __table_args__ = (
        UniqueConstraint(
            "candidate_id",
            "version",
            name="uq_clip_candidate_version",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_clip_version",
        ),
        CheckConstraint(
            "duration_seconds > 0",
            name="ck_clip_duration",
        ),
        CheckConstraint(
            "file_size_bytes > 0",
            name="ck_clip_file_size",
        ),
        CheckConstraint(
            "quality_status IN "
            "('passed', 'passed_with_warnings', 'failed')",
            name="ck_clip_quality_status",
        ),
        CheckConstraint(
            "review_status IN "
            "('not_ready', 'pending_review', "
            "'approved', 'rejected')",
            name="ck_clip_review_status",
        ),
        CheckConstraint(
            "review_status != 'approved' "
            "OR quality_status IN "
            "('passed', 'passed_with_warnings')",
            name="ck_clip_approval_quality",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    candidate_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "candidates.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
    )

    title: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    hashtags: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    clip_path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        unique=True,
    )

    caption_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    duration_seconds: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    width: Mapped[int] = mapped_column(
        Integer,
        default=720,
        nullable=False,
    )

    height: Mapped[int] = mapped_column(
        Integer,
        default=1280,
        nullable=False,
    )

    video_codec: Mapped[str] = mapped_column(
        String(50),
        default="h264",
        nullable=False,
    )

    audio_codec: Mapped[str] = mapped_column(
        String(50),
        default="aac",
        nullable=False,
    )

    quality_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        index=True,
    )

    quality_report: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    review_status: Mapped[str] = mapped_column(
        String(30),
        default="pending_review",
        nullable=False,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )
