from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ContentRightsEvidenceRecord(Base):

    __tablename__ = "content_rights_evidence"

    __table_args__ = (

        CheckConstraint(
            "basis IN ("
            "'owned', "
            "'licensed', "
            "'creator_permission', "
            "'public_domain', "
            "'unknown'"
            ")",
            name="ck_content_rights_basis",
        ),

        CheckConstraint(
            "length(trim(evidence_reference)) "
            "BETWEEN 1 AND 2000",
            name="ck_content_rights_reference",
        ),

        CheckConstraint(
            "length(trim(verified_by)) "
            "BETWEEN 1 AND 200",
            name="ck_content_rights_verifier",
        ),

        CheckConstraint(
            "valid_from IS NULL "
            "OR expires_at IS NULL "
            "OR expires_at > valid_from",
            name="ck_content_rights_validity",
        ),

        CheckConstraint(
            "verified_at <= created_at",
            name="ck_content_rights_verification_time",
        ),

        CheckConstraint(
            "editing_allowed IN (0, 1) "
            "AND redistribution_allowed IN (0, 1) "
            "AND commercial_use_allowed IN (0, 1) "
            "AND revoked IN (0, 1)",
            name="ck_content_rights_boolean_values",
        ),

        CheckConstraint(
            "("
            "revoked = false "
            "AND revoked_at IS NULL "
            "AND revocation_reason IS NULL"
            ") OR ("
            "revoked = true "
            "AND revoked_at IS NOT NULL "
            "AND revoked_at >= created_at "
            "AND revocation_reason IS NOT NULL "
            "AND length(trim(revocation_reason)) "
            "BETWEEN 1 AND 2000"
            ")",
            name="ck_content_rights_revocation",
        ),

        Index(
            "ix_content_rights_workspace_video",
            "workspace_id",
            "video_id",
        ),

        Index(
            "ix_content_rights_video_created",
            "video_id",
            "created_at",
        ),

    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "workspaces.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    video_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "videos.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    basis: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    evidence_reference: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    verified_by: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    valid_from: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    editing_allowed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

    redistribution_allowed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

    commercial_use_allowed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

    revoked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    revocation_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
