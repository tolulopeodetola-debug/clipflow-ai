"""Persisted verified post metric snapshots. Missing provider metrics stay null."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"
    __table_args__ = (
        UniqueConstraint("plan_id", "observed_at", name="uq_metric_snapshot_plan_time"),
        CheckConstraint("views IS NULL OR views >= 0", name="ck_metric_views"),
        CheckConstraint("likes IS NULL OR likes >= 0", name="ck_metric_likes"),
        CheckConstraint("comments IS NULL OR comments >= 0", name="ck_metric_comments"),
        CheckConstraint("shares IS NULL OR shares >= 0", name="ck_metric_shares"),
        CheckConstraint(
            "watch_time_seconds IS NULL OR watch_time_seconds >= 0",
            name="ck_metric_watch_time",
        ),
        CheckConstraint(
            "retention_pct IS NULL OR (retention_pct >= 0 AND retention_pct <= 100)",
            name="ck_metric_retention",
        ),
        CheckConstraint(
            "source IN ('provider_api','operator_verified')",
            name="ck_metric_source",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("export_plans.id"), index=True)
    destination_id: Mapped[str] = mapped_column(ForeignKey("destinations.id"), index=True)
    clip_asset_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    remote_id: Mapped[str] = mapped_column(String(200))
    niche: Mapped[str | None] = mapped_column(String(120))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    views: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    watch_time_seconds: Mapped[float | None] = mapped_column(Float)
    retention_pct: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), default="provider_api")
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
