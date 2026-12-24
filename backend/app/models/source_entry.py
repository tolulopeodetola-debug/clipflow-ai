from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SourceEntry(Base):
    """One provenance record per upload or import row, including failures."""
    __tablename__ = "source_entries"
    __table_args__ = (
        Index("ix_sources_identity", "workspace_id", "identity"),
        Index("ix_sources_video", "workspace_id", "video_id"),
        Index("ix_sources_batch", "workspace_id", "batch_id", "row_number"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"))
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"))
    batch_id: Mapped[str] = mapped_column(String(36))
    row_number: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(24))
    platform: Mapped[str | None] = mapped_column(String(40))
    identity: Mapped[str | None] = mapped_column(String(512))
    creator: Mapped[str | None] = mapped_column(String(200))
    niche: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(String(300))
    duplicate_of: Mapped[str | None] = mapped_column(ForeignKey("source_entries.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               default=lambda: datetime.now(timezone.utc))
