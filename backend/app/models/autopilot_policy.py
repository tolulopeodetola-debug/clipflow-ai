import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    null,
    text,
)

from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base

from app.services.autopilot_config import (
    get_default_autopilot_configuration,
)


def utc_now():
    return datetime.now(timezone.utc)


def default_configuration():
    return (
        get_default_autopilot_configuration()
        .to_dict()
    )


class AutopilotPolicy(Base):

    __tablename__ = "autopilot_policies"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "version",
            name="uq_autopilot_policy_workspace_version",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_autopilot_policy_version",
        ),
        Index(
            "uq_autopilot_policy_active_workspace",
            "workspace_id",
            unique=True,
            sqlite_where=text("is_active = 1"),
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(
        String(200),
        default="Default autopilot policy",
        nullable=False,
    )

    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
    )

    configuration: Mapped[dict] = mapped_column(
        JSON(none_as_null=True),
        default=default_configuration,
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    @validates("configuration")
    def validate_configuration_null(self, key, value):
        """
        Preserve the distinction between omitted configuration
        and explicitly supplied None.

        Explicit None becomes SQL NULL so the database
        NOT NULL constraint rejects it.
        """
        if value is None:
            return null()

        return value
