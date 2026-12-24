"""Local destination profiles and manual export plans. No credentials."""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = depends_on = None


def upgrade():
    op.create_table("destinations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("handle", sa.String(100), nullable=False),
        sa.Column("timezone_name", sa.String(80), nullable=False),
        sa.Column("daily_limit", sa.Integer(), nullable=False),
        sa.Column("spacing_minutes", sa.Integer(), nullable=False),
        sa.UniqueConstraint("workspace_id", "platform", "handle", name="uq_destination"),
        sa.CheckConstraint("daily_limit BETWEEN 1 AND 1000", name="ck_destination_limit"),
        sa.CheckConstraint("spacing_minutes BETWEEN 1 AND 1440", name="ck_destination_spacing"))
    op.create_table("export_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("destination_id", sa.String(36), sa.ForeignKey("destinations.id"), nullable=False),
        sa.Column("handoff_id", sa.String(36), sa.ForeignKey("publishing_handoffs.id"), nullable=False),
        sa.Column("planned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("destination_id", "handoff_id", name="uq_export_destination_handoff"),
        sa.CheckConstraint("status IN ('planned','cancelled')", name="ck_export_status"))
    op.create_index("ix_export_plans_destination_id", "export_plans", ["destination_id"])


def downgrade():
    op.drop_table("export_plans")
    op.drop_table("destinations")
