from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Destination(Base):
    __tablename__ = "destinations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform", "handle", name="uq_destination"),
        CheckConstraint("daily_limit BETWEEN 1 AND 1000", name="ck_destination_limit"),
        CheckConstraint("spacing_minutes BETWEEN 1 AND 1440", name="ck_destination_spacing"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"))
    platform: Mapped[str] = mapped_column(String(32))
    handle: Mapped[str] = mapped_column(String(100))
    timezone_name: Mapped[str] = mapped_column(String(80))
    daily_limit: Mapped[int] = mapped_column(Integer)
    spacing_minutes: Mapped[int] = mapped_column(Integer)


class ExportPlan(Base):
    __tablename__ = "export_plans"
    __table_args__ = (
        UniqueConstraint("destination_id", "handoff_id", name="uq_export_destination_handoff"),
        CheckConstraint("status IN ('planned','cancelled')", name="ck_export_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    destination_id: Mapped[str] = mapped_column(ForeignKey("destinations.id"), index=True)
    handoff_id: Mapped[str] = mapped_column(ForeignKey("publishing_handoffs.id"))
    planned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                               default=lambda: datetime.now(timezone.utc),
                                               onupdate=lambda: datetime.now(timezone.utc))
