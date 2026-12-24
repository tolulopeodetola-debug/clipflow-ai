from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SourceObservation(Base):
    __tablename__ = "source_observations"
    __table_args__ = (UniqueConstraint("video_id", "kind", "version", name="uq_source_observation"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id"))
    kind: Mapped[str] = mapped_column(String(32))
    version: Mapped[int]
    citation: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(800))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
