import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utc_now():
    return datetime.now(timezone.utc)


def default_weights():
    return {
        "engagement": 20,
        "virality": 20,
        "trending": 15,
        "views": 15,
        "retention": 10,
        "hook": 10,
        "audience_relevance": 5,
        "uniqueness": 5,
    }


def default_thresholds():
    return {
        "engagement": 80,
        "virality": 80,
        "trending": 65,
        "views": 75,
        "retention": 75,
        "hook": 80,
        "audience_relevance": 75,
        "uniqueness": 70,
    }


class ScoringPolicy(Base):

    __tablename__ = "scoring_policies"

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "version",
            name="uq_scoring_policy_workspace_version",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_scoring_policy_version",
        ),
        CheckConstraint(
            "minimum_overall_score >= 0 "
            "AND minimum_overall_score <= 100",
            name="ck_scoring_policy_overall",
        ),
        CheckConstraint(
            "minimum_confidence >= 0 "
            "AND minimum_confidence <= 100",
            name="ck_scoring_policy_confidence",
        ),
        Index(
            "uq_scoring_policy_active_workspace",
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
        default="Default scoring policy",
        nullable=False,
    )

    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
    )

    weights: Mapped[dict] = mapped_column(
        JSON,
        default=default_weights,
        nullable=False,
    )

    thresholds: Mapped[dict] = mapped_column(
        JSON,
        default=default_thresholds,
        nullable=False,
    )

    minimum_overall_score: Mapped[float] = mapped_column(
        Float,
        default=80.0,
        nullable=False,
    )

    minimum_confidence: Mapped[float] = mapped_column(
        Float,
        default=70.0,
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
