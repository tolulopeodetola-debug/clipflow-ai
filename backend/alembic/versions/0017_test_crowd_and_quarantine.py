"""Add panel_sessions, panel_votes, and quarantined_clips tables (V1.1 Test Crowd & 30-day Quarantine)."""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "panel_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("clip_asset_id", sa.String(36), sa.ForeignKey("clip_assets.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("judge_mode", sa.String(24), nullable=False, server_default="heuristic_local"),
        sa.Column("panel_size", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("nomination_threshold", sa.Float(), nullable=False, server_default="60.0"),
        sa.Column("min_avg_score", sa.Float(), nullable=False, server_default="65.0"),
        sa.Column("yes_votes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("no_votes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("approval_pct", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("average_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("verdict", sa.String(24), nullable=False),
        sa.Column("human_override_verdict", sa.String(24)),
        sa.Column("human_override_reason", sa.String(500)),
        sa.Column("human_override_at", sa.DateTime(timezone=True)),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "judge_mode IN ('openai_ai','heuristic_local','hybrid')",
            name="ck_panel_judge_mode",
        ),
        sa.CheckConstraint(
            "verdict IN ('nominated','quarantined')",
            name="ck_panel_verdict",
        ),
        sa.CheckConstraint(
            "human_override_verdict IS NULL OR human_override_verdict IN ('nominated','quarantined')",
            name="ck_panel_override_verdict",
        ),
    )
    op.create_index("ix_panel_sessions_workspace_id", "panel_sessions", ["workspace_id"])
    op.create_index("ix_panel_sessions_clip_asset_id", "panel_sessions", ["clip_asset_id"])
    op.create_index("ix_panel_sessions_created_at", "panel_sessions", ["created_at"])

    op.create_table(
        "panel_votes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("panel_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("judge_type", sa.String(16), nullable=False, server_default="ai_persona"),
        sa.Column("persona_id", sa.String(64), nullable=False),
        sa.Column("persona_name", sa.String(100), nullable=False),
        sa.Column("persona_role", sa.String(160), nullable=False),
        sa.Column("vote", sa.String(16), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("hook_reaction", sa.String(200), nullable=False),
        sa.Column("critique", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("judge_type IN ('ai_persona','human')", name="ck_panel_vote_type"),
        sa.CheckConstraint("vote IN ('nominate','pass')", name="ck_panel_vote_choice"),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_panel_vote_score"),
    )
    op.create_index("ix_panel_votes_session_id", "panel_votes", ["session_id"])

    op.create_table(
        "quarantined_clips",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("clip_asset_id", sa.String(36), sa.ForeignKey("clip_assets.id"), nullable=False),
        sa.Column("panel_session_id", sa.String(36), sa.ForeignKey("panel_sessions.id")),
        sa.Column("original_clip_path", sa.String(500), nullable=False),
        sa.Column("quarantine_clip_path", sa.String(500), nullable=False),
        sa.Column("original_caption_path", sa.String(500)),
        sa.Column("quarantine_caption_path", sa.String(500)),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(64)),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="quarantined"),
        sa.Column("quarantined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delete_after_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restored_at", sa.DateTime(timezone=True)),
        sa.Column("purged_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('quarantined','restored','purged')",
            name="ck_quarantine_status",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_quarantine_size"),
    )
    op.create_index("ix_quarantined_clips_workspace_id", "quarantined_clips", ["workspace_id"])
    op.create_index("ix_quarantined_clips_clip_asset_id", "quarantined_clips", ["clip_asset_id"])
    op.create_index("ix_quarantined_clips_delete_after_at", "quarantined_clips", ["delete_after_at"])


def downgrade():
    op.drop_table("quarantined_clips")
    op.drop_table("panel_votes")
    op.drop_table("panel_sessions")
