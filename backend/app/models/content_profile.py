"""Multi-profile content brand configuration mapped 1-to-1 with an isolated Workspace."""
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now():
    return datetime.now(timezone.utc)


class ContentProfile(Base):
    """Independent automated content brand profile backed by an isolated Workspace."""

    __tablename__ = "content_profiles"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'paused', 'archived')", name="ck_profile_status"),
        CheckConstraint("min_clip_seconds BETWEEN 10 AND 90", name="ck_profile_min_clip"),
        CheckConstraint("max_clip_seconds BETWEEN 15 AND 180", name="ck_profile_max_clip"),
        CheckConstraint("max_clip_seconds >= min_clip_seconds", name="ck_profile_clip_range"),
        CheckConstraint("max_clips_per_video BETWEEN 1 AND 10", name="ck_profile_max_clips"),
        CheckConstraint("daily_post_target BETWEEN 1 AND 50", name="ck_profile_daily_target"),
        CheckConstraint(
            "framing_mode IN ('pad', 'blur_fill', 'smart_crop')",
            name="ck_profile_framing_mode",
        ),
        CheckConstraint(
            "caption_style IN ('bold_yellow', 'clean_white', 'neon_cyan', 'minimal_lower')",
            name="ck_profile_caption_style",
        ),
        CheckConstraint(
            "review_mode IN ('human_review', 'hybrid_autopilot', 'full_autopilot')",
            name="ck_profile_review_mode",
        ),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    category: Mapped[str] = mapped_column(String(80), default="Custom Niche", nullable=False)
    niche: Mapped[str] = mapped_column(String(200), default="General Short-Form", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)

    # Profile-specific content sources: creators, YouTube channels, handles, and discovery keywords
    seed_creators_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    seed_channels_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    keywords_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    # Customized clipping rules and AI selection criteria
    min_clip_seconds: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    max_clip_seconds: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    max_clips_per_video: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    selection_criteria: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # Unique branding, captions, watermark, and editing style
    watermark_handle: Mapped[str | None] = mapped_column(String(24), nullable=True)
    framing_mode: Mapped[str] = mapped_column(String(20), default="blur_fill", nullable=False)
    caption_style: Mapped[str] = mapped_column(String(30), default="bold_yellow", nullable=False)
    audio_loudnorm: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Independent publishing target and review automation mode
    daily_post_target: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    review_mode: Mapped[str] = mapped_column(String(30), default="hybrid_autopilot", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )
