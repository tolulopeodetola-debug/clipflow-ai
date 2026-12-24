"""Audit tombstones for retention planning and executed storage cleanup."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CleanupEvent(Base):
    __tablename__ = "cleanup_events"
    __table_args__ = (
        CheckConstraint(
            "artifact_type IN ('intermediate_audio','original_video','published_clip')",
            name="ck_cleanup_artifact_type",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_cleanup_size"),
        CheckConstraint(
            "status IN ('planned','deleted','skipped','missing')",
            name="ck_cleanup_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    artifact_type: Mapped[str] = mapped_column(String(32))
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id"), index=True)
    clip_asset_id: Mapped[str | None] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    relative_path: Mapped[str] = mapped_column(String(500))
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24))
    tombstone_json: Mapped[dict] = mapped_column(JSON, default=dict)
