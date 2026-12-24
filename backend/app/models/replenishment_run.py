"""Audit log for idle-window autonomous replenishment evaluations and runs."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ReplenishmentRun(Base):
    __tablename__ = "replenishment_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('blocked','no_candidates','previewed','enqueued')",
            name="ck_replenishment_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(24))
    idle_hours: Mapped[int] = mapped_column(Integer)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    blockers_json: Mapped[list] = mapped_column(JSON, default=list)
    selected_video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id"))
    created_job_id: Mapped[str | None] = mapped_column(ForeignKey("processing_jobs.id"))
    rationale: Mapped[str] = mapped_column(String(500))
