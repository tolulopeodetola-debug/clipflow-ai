"""Add metric snapshots, replenishment runs, cleanup tombstones, and cleanup preferences."""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "lifecycle_settings",
        sa.Column("automatic_cleanup", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "lifecycle_settings",
        sa.Column("cleanup_frequency", sa.String(20), nullable=False, server_default="daily"),
    )
    op.create_table(
        "metric_snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("export_plans.id"), nullable=False),
        sa.Column("destination_id", sa.String(36), sa.ForeignKey("destinations.id"), nullable=False),
        sa.Column("clip_asset_id", sa.String(36), sa.ForeignKey("clip_assets.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("remote_id", sa.String(200), nullable=False),
        sa.Column("niche", sa.String(120)),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("views", sa.Integer()),
        sa.Column("likes", sa.Integer()),
        sa.Column("comments", sa.Integer()),
        sa.Column("shares", sa.Integer()),
        sa.Column("watch_time_seconds", sa.Float()),
        sa.Column("retention_pct", sa.Float()),
        sa.Column("source", sa.String(32), nullable=False, server_default="provider_api"),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("plan_id", "observed_at", name="uq_metric_snapshot_plan_time"),
        sa.CheckConstraint("views IS NULL OR views >= 0", name="ck_metric_views"),
        sa.CheckConstraint("likes IS NULL OR likes >= 0", name="ck_metric_likes"),
        sa.CheckConstraint("comments IS NULL OR comments >= 0", name="ck_metric_comments"),
        sa.CheckConstraint("shares IS NULL OR shares >= 0", name="ck_metric_shares"),
        sa.CheckConstraint(
            "watch_time_seconds IS NULL OR watch_time_seconds >= 0",
            name="ck_metric_watch_time",
        ),
        sa.CheckConstraint(
            "retention_pct IS NULL OR (retention_pct >= 0 AND retention_pct <= 100)",
            name="ck_metric_retention",
        ),
        sa.CheckConstraint(
            "source IN ('provider_api','operator_verified')",
            name="ck_metric_source",
        ),
    )
    op.create_index("ix_metric_snapshots_workspace_id", "metric_snapshots", ["workspace_id"])
    op.create_index("ix_metric_snapshots_plan_id", "metric_snapshots", ["plan_id"])
    op.create_index("ix_metric_snapshots_destination_id", "metric_snapshots", ["destination_id"])
    op.create_index("ix_metric_snapshots_clip_asset_id", "metric_snapshots", ["clip_asset_id"])

    op.create_table(
        "replenishment_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("idle_hours", sa.Integer(), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True)),
        sa.Column("blockers_json", sa.JSON(), nullable=False),
        sa.Column("selected_video_id", sa.String(36), sa.ForeignKey("videos.id")),
        sa.Column("created_job_id", sa.String(36), sa.ForeignKey("processing_jobs.id")),
        sa.Column("rationale", sa.String(500), nullable=False),
        sa.CheckConstraint(
            "status IN ('blocked','no_candidates','previewed','enqueued')",
            name="ck_replenishment_status",
        ),
    )
    op.create_index("ix_replenishment_runs_workspace_id", "replenishment_runs", ["workspace_id"])

    op.create_table(
        "cleanup_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("artifact_type", sa.String(32), nullable=False),
        sa.Column("video_id", sa.String(36), sa.ForeignKey("videos.id")),
        sa.Column("clip_asset_id", sa.String(36), sa.ForeignKey("clip_assets.id")),
        sa.Column("relative_path", sa.String(500), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("tombstone_json", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "artifact_type IN ('intermediate_audio','original_video','published_clip')",
            name="ck_cleanup_artifact_type",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_cleanup_size"),
        sa.CheckConstraint(
            "status IN ('planned','deleted','skipped','missing')",
            name="ck_cleanup_status",
        ),
    )
    op.create_index("ix_cleanup_events_workspace_id", "cleanup_events", ["workspace_id"])
    op.create_index("ix_cleanup_events_video_id", "cleanup_events", ["video_id"])
    op.create_index("ix_cleanup_events_clip_asset_id", "cleanup_events", ["clip_asset_id"])


def downgrade():
    op.drop_table("cleanup_events")
    op.drop_table("replenishment_runs")
    op.drop_table("metric_snapshots")
    op.drop_column("lifecycle_settings", "cleanup_frequency")
    op.drop_column("lifecycle_settings", "automatic_cleanup")
