"""Non-secret connection metadata and branding binding per destination account."""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DestinationConnection(Base):
    __tablename__ = "destination_connections"
    __table_args__ = (
        CheckConstraint(
            "status IN ('disconnected','connected','revoked','error')",
            name="ck_dest_conn_status",
        ),
    )

    destination_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("destinations.id"), primary_key=True
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id"), index=True
    )
    platform: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="disconnected")
    external_account_id: Mapped[str | None] = mapped_column(String(200))
    credential_ref: Mapped[str | None] = mapped_column(String(255))
    granted_scopes_json: Mapped[list] = mapped_column(JSON, default=list)
    brand_handle: Mapped[str | None] = mapped_column(String(100))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
