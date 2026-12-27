"""Add content_profiles table for multi-profile, multi-niche, multi-account brand management."""
from alembic import op
import sqlalchemy as sa


revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_profiles",
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("category", sa.String(length=80), nullable=False, server_default="Custom Niche"),
        sa.Column("niche", sa.String(length=200), nullable=False, server_default="General Short-Form"),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("seed_creators_json", sa.JSON(), nullable=False),
        sa.Column("seed_channels_json", sa.JSON(), nullable=False),
        sa.Column("keywords_json", sa.JSON(), nullable=False),
        sa.Column("min_clip_seconds", sa.Integer(), nullable=False, server_default=sa.text("30")),
        sa.Column("max_clip_seconds", sa.Integer(), nullable=False, server_default=sa.text("90")),
        sa.Column("max_clips_per_video", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("selection_criteria", sa.Text(), nullable=False, server_default=""),
        sa.Column("watermark_handle", sa.String(length=24), nullable=True),
        sa.Column("framing_mode", sa.String(length=20), nullable=False, server_default="blur_fill"),
        sa.Column("caption_style", sa.String(length=30), nullable=False, server_default="bold_yellow"),
        sa.Column("audio_loudnorm", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("daily_post_target", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("review_mode", sa.String(length=30), nullable=False, server_default="hybrid_autopilot"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'paused', 'archived')", name="ck_profile_status"),
        sa.CheckConstraint("min_clip_seconds BETWEEN 10 AND 90", name="ck_profile_min_clip"),
        sa.CheckConstraint("max_clip_seconds BETWEEN 15 AND 180", name="ck_profile_max_clip"),
        sa.CheckConstraint("max_clip_seconds >= min_clip_seconds", name="ck_profile_clip_range"),
        sa.CheckConstraint("max_clips_per_video BETWEEN 1 AND 10", name="ck_profile_max_clips"),
        sa.CheckConstraint("daily_post_target BETWEEN 1 AND 50", name="ck_profile_daily_target"),
        sa.CheckConstraint("framing_mode IN ('pad', 'blur_fill', 'smart_crop')", name="ck_profile_framing_mode"),
        sa.CheckConstraint(
            "caption_style IN ('bold_yellow', 'clean_white', 'neon_cyan', 'minimal_lower')",
            name="ck_profile_caption_style",
        ),
        sa.CheckConstraint(
            "review_mode IN ('human_review', 'hybrid_autopilot', 'full_autopilot')",
            name="ck_profile_review_mode",
        ),
    )


def downgrade() -> None:
    op.drop_table("content_profiles")
