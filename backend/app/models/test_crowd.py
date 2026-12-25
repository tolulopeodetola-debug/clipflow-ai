"""Test-crowd judging sessions, individual panelist votes, and 30-day quarantine records."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PanelSession(Base):
    __tablename__ = "panel_sessions"
    __table_args__ = (
        CheckConstraint(
            "judge_mode IN ('openai_ai','heuristic_local','hybrid')",
            name="ck_panel_judge_mode",
        ),
        CheckConstraint(
            "verdict IN ('nominated','quarantined')",
            name="ck_panel_verdict",
        ),
        CheckConstraint(
            "human_override_verdict IS NULL OR human_override_verdict IN ('nominated','quarantined')",
            name="ck_panel_override_verdict",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    clip_asset_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    vision_model: Mapped[str | None] = mapped_column(String(100))
    media_sha256: Mapped[str | None] = mapped_column(String(64))
    platform: Mapped[str] = mapped_column(String(32))
    judge_mode: Mapped[str] = mapped_column(String(24), default="heuristic_local")
    panel_size: Mapped[int] = mapped_column(Integer, default=5)
    nomination_threshold: Mapped[float] = mapped_column(Float, default=60.0)
    min_avg_score: Mapped[float] = mapped_column(Float, default=65.0)
    yes_votes: Mapped[int] = mapped_column(Integer, default=0)
    no_votes: Mapped[int] = mapped_column(Integer, default=0)
    approval_pct: Mapped[float] = mapped_column(Float, default=0.0)
    average_score: Mapped[float] = mapped_column(Float, default=0.0)
    verdict: Mapped[str] = mapped_column(String(24))
    human_override_verdict: Mapped[str | None] = mapped_column(String(24))
    human_override_reason: Mapped[str | None] = mapped_column(String(500))
    human_override_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


class PanelVote(Base):
    __tablename__ = "panel_votes"
    __table_args__ = (
        CheckConstraint("judge_type IN ('ai_persona','human')", name="ck_panel_vote_type"),
        CheckConstraint("vote IN ('nominate','pass')", name="ck_panel_vote_choice"),
        CheckConstraint("score >= 0 AND score <= 100", name="ck_panel_vote_score"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(
        ForeignKey("panel_sessions.id", ondelete="CASCADE"), index=True
    )
    judge_type: Mapped[str] = mapped_column(String(16), default="ai_persona")
    persona_id: Mapped[str] = mapped_column(String(64))
    persona_name: Mapped[str] = mapped_column(String(100))
    persona_role: Mapped[str] = mapped_column(String(160))
    vote: Mapped[str] = mapped_column(String(16))
    score: Mapped[float] = mapped_column(Float)
    hook_reaction: Mapped[str] = mapped_column(String(200))
    critique: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class QuarantinedClip(Base):
    __tablename__ = "quarantined_clips"
    __table_args__ = (
        CheckConstraint(
            "status IN ('quarantined','restored','purged')",
            name="ck_quarantine_status",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_quarantine_size"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), index=True)
    clip_asset_id: Mapped[str] = mapped_column(ForeignKey("clip_assets.id"), index=True)
    panel_session_id: Mapped[str | None] = mapped_column(ForeignKey("panel_sessions.id"))
    original_clip_path: Mapped[str] = mapped_column(String(500))
    quarantine_clip_path: Mapped[str] = mapped_column(String(500))
    original_caption_path: Mapped[str | None] = mapped_column(String(500))
    quarantine_caption_path: Mapped[str | None] = mapped_column(String(500))
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(24), default="quarantined")
    quarantined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    delete_after_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
