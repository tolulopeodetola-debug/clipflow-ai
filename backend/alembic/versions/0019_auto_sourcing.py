"""Add auto_sourcing_configs and auto_sourcing_runs tables for inactivity YouTube sourcing."""
from alembic import op
import sqlalchemy as sa


revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auto_sourcing_configs",
        sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("inactivity_days", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("max_videos_per_run", sa.Integer(), nullable=False, server_default=sa.text("2")),
        sa.Column("auto_approve_youtube_download", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("auto_queue_clipping", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("auto_record_rights", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("target_platforms_json", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("inactivity_days BETWEEN 1 AND 30", name="ck_auto_sourcing_days"),
        sa.CheckConstraint("max_videos_per_run BETWEEN 1 AND 10", name="ck_auto_sourcing_max_videos"),
    )
    op.create_table(
        "auto_sourcing_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("triggered_at", sa.DateTime(), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("forced", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("inactivity_days", sa.Integer(), nullable=False),
        sa.Column("last_manual_source_at", sa.DateTime(), nullable=True),
        sa.Column("elapsed_hours", sa.Float(), nullable=True),
        sa.Column("seed_creators_json", sa.JSON(), nullable=False),
        sa.Column("discovered_videos_json", sa.JSON(), nullable=False),
        sa.Column("acquired_video_ids_json", sa.JSON(), nullable=False),
        sa.Column("queued_job_ids_json", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.String(length=500), nullable=False),
    )
    op.create_index("ix_auto_sourcing_runs_workspace_id", "auto_sourcing_runs", ["workspace_id"])
    op.create_index("ix_auto_sourcing_runs_triggered_at", "auto_sourcing_runs", ["triggered_at"])


def downgrade() -> None:
    op.drop_index("ix_auto_sourcing_runs_triggered_at", table_name="auto_sourcing_runs")
    op.drop_index("ix_auto_sourcing_runs_workspace_id", table_name="auto_sourcing_runs")
    op.drop_table("auto_sourcing_runs")
    op.drop_table("auto_sourcing_configs")
