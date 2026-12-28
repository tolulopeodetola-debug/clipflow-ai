"""Append-only owner decisions. A manual report never creates a provider receipt."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PlanDecision(Base):
    __tablename__ = "plan_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("export_plans.id"), index=True)
    state: Mapped[str] = mapped_column(String(32))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSON)
    post_key: Mapped[str | None] = mapped_column(String(512), unique=True)


class EditLineage(Base):
    __tablename__ = "edit_lineage"

    clip_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), primary_key=True)
    parent_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    root_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(64), unique=True)
    settings: Mapped[dict] = mapped_column(JSON)


class StagedMedia(Base):
    """Storage receipt. Signed URLs and credentials never enter SQLite."""
    __tablename__ = "staged_media"

    plan_id: Mapped[str] = mapped_column(ForeignKey("export_plans.id"), primary_key=True)
    media_sha256: Mapped[str] = mapped_column(String(64))
    location_hash: Mapped[str] = mapped_column(String(64))
    object_key: Mapped[str] = mapped_column(String(256))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
