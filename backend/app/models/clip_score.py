import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utc_now():
    return datetime.now(timezone.utc)


SCORE_FIELDS = (
    "engagement_score",
    "virality_score",
    "trending_score",
    "views_score",
    "retention_score",
    "hook_score",
    "audience_relevance_score",
    "uniqueness_score",
    "overall_score",
    "confidence_score",
)


class ClipScore(Base):

    __tablename__ = "clip_scores"

    __table_args__ = (
        CheckConstraint(
            "scoring_stage IN ('preliminary', 'final')",
            name="ck_clip_score_stage",
        ),
        CheckConstraint(
            "eligibility_status IN "
            "('pending', 'eligible', 'blocked', "
            "'insufficient_evidence')",
            name="ck_clip_score_eligibility",
        ),
        CheckConstraint(
            "(scoring_stage = 'preliminary' "
            "AND clip_asset_id IS NULL) "
            "OR "
            "(scoring_stage = 'final' "
            "AND clip_asset_id IS NOT NULL)",
            name="ck_clip_score_stage_asset",
        ),
        CheckConstraint(
            "eligibility_status != 'eligible' "
            "OR (overall_score IS NOT NULL "
            "AND confidence_score IS NOT NULL)",
            name="ck_clip_score_eligible_values",
        ),
        *(
            CheckConstraint(
                f"{field} IS NULL OR "
                f"({field} >= 0 AND {field} <= 100)",
                name=f"ck_clip_score_{field}_range",
            )
            for field in SCORE_FIELDS
        ),
        Index(
            "ix_clip_scores_candidate_stage_created",
            "candidate_id",
            "scoring_stage",
            "created_at",
        ),
        Index(
            "ix_clip_scores_asset_created",
            "clip_asset_id",
            "created_at",
        ),

        Index(
            "uq_clip_scores_preliminary_identity",
            "candidate_id",
            "policy_id",
            unique=True,
            sqlite_where=text(
                "scoring_stage = 'preliminary'"
            ),
            postgresql_where=text(
                "scoring_stage = 'preliminary'"
            ),
        ),
        Index(
            "uq_clip_scores_final_identity",
            "clip_asset_id",
            "policy_id",
            unique=True,
            sqlite_where=text(
                "scoring_stage = 'final'"
            ),
            postgresql_where=text(
                "scoring_stage = 'final'"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    candidate_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "candidates.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    clip_asset_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey(
            "clip_assets.id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )

    policy_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "scoring_policies.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )

    scoring_stage: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    engagement_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    virality_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    trending_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    views_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    retention_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    hook_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    audience_relevance_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    uniqueness_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    overall_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        index=True,
    )

    confidence_score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    evidence: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    reasoning: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    eligibility_status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        nullable=False,
        index=True,
    )

    blockers: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    model_name: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    scoring_engine_version: Mapped[str] = mapped_column(
        String(50),
        default="1.0",
        nullable=False,
    )

    policy_snapshot: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
        index=True,
    )
