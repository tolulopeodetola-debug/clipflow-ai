"""Workspace retention preferences, activity clock and local source pins."""
from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "lifecycle_settings",
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("idle_hours", sa.Integer(), nullable=False),
        sa.Column("original_days", sa.Integer(), nullable=False),
        sa.Column("clip_days", sa.Integer(), nullable=False),
        sa.Column("audio_days", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("last_activity", sa.DateTime(timezone=True)),
        sa.CheckConstraint("idle_hours BETWEEN 24 AND 36", name="ck_refill_idle"),
        sa.CheckConstraint("original_days > 0 AND clip_days > 0 AND audio_days > 0", name="ck_lifecycle_days"),
    )
    op.create_table(
        "source_protection",
        sa.Column("video_id", sa.String(36), sa.ForeignKey("videos.id"), primary_key=True),
        sa.Column("pinned", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("source_protection")
    op.drop_table("lifecycle_settings")
