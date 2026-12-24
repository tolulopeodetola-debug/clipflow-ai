from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LifecycleSettings(Base):
    __tablename__ = "lifecycle_settings"
    __table_args__ = (
        CheckConstraint("idle_hours BETWEEN 24 AND 36", name="ck_refill_idle"),
        CheckConstraint("original_days > 0 AND clip_days > 0 AND audio_days > 0", name="ck_lifecycle_days"),
    )
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    idle_hours: Mapped[int] = mapped_column(Integer, default=24)
    original_days: Mapped[int] = mapped_column(Integer, default=90)
    clip_days: Mapped[int] = mapped_column(Integer, default=90)
    audio_days: Mapped[int] = mapped_column(Integer, default=7)
    automatic_cleanup: Mapped[bool] = mapped_column(Boolean, default=True)
    cleanup_frequency: Mapped[str] = mapped_column(String(20), default="daily")
    version: Mapped[int] = mapped_column(Integer, default=0)
    last_activity: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceProtection(Base):
    __tablename__ = "source_protection"
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id"), primary_key=True)
    pinned: Mapped[bool] = mapped_column(Boolean)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
