"""Auto-sourcing policy and audit history for inactivity-triggered YouTube discovery."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AutoSourcingConfig(Base):
    __tablename__ = "auto_sourcing_configs"
    __table_args__ = (
        CheckConstraint("inactivity_days BETWEEN 1 AND 30", name="ck_auto_sourcing_days"),
        CheckConstraint("max_videos_per_run BETWEEN 1 AND 10", name="ck_auto_sourcing_max_videos"),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    inactivity_days: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    max_videos_per_run: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    auto_approve_youtube_download: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    auto_queue_clipping: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    auto_record_rights: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    target_platforms_json: Mapped[list] = mapped_column(
        JSON, default=lambda: ["YouTube Shorts"], nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class AutoSourcingRun(Base):
    __tablename__ = "auto_sourcing_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), index=True, nullable=False
    )
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), index=True, nullable=False
    )
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    forced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    inactivity_days: Mapped[int] = mapped_column(Integer, nullable=False)
    last_manual_source_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    elapsed_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    seed_creators_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    discovered_videos_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    acquired_video_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    queued_job_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    rationale: Mapped[str] = mapped_column(String(500), nullable=False)
