"""Add worker_heartbeats and operational_alerts tables."""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_name", sa.String(32), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="healthy"),
        sa.Column("pid", sa.Integer()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_cycle_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500)),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "worker_name IN ('processing','autopilot','delivery','lifecycle','supervisor')",
            name="ck_worker_heartbeat_name",
        ),
        sa.CheckConstraint(
            "status IN ('healthy','degraded','error','stopped')",
            name="ck_worker_heartbeat_status",
        ),
    )
    op.create_table(
        "operational_alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False, server_default="warning"),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "severity IN ('info','warning','critical')",
            name="ck_operational_alert_severity",
        ),
    )
    op.create_index("ix_operational_alerts_workspace_id", "operational_alerts", ["workspace_id"])
    op.create_index("ix_operational_alerts_created_at", "operational_alerts", ["created_at"])


def downgrade():
    op.drop_table("operational_alerts")
    op.drop_table("worker_heartbeats")
