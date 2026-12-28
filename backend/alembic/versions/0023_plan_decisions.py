"""Separate local planning, publishing permission and reported delivery. Preserve edit ancestry."""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = depends_on = None


def upgrade():
    op.create_table("plan_decisions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("export_plans.id"), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("post_key", sa.String(512), unique=True))
    op.create_index("ix_plan_decisions_plan_id", "plan_decisions", ["plan_id"])
    op.create_table("edit_lineage",
        sa.Column("clip_id", sa.String(36), sa.ForeignKey("clip_assets.id"), primary_key=True),
        sa.Column("parent_id", sa.String(36), sa.ForeignKey("clip_assets.id"), nullable=False),
        sa.Column("root_id", sa.String(36), sa.ForeignKey("clip_assets.id"), nullable=False),
        sa.Column("request_key", sa.String(64), unique=True, nullable=False),
        sa.Column("settings", sa.JSON, nullable=False))
    for column in ("parent_id", "root_id"):
        op.create_index("ix_edit_lineage_"+column, "edit_lineage", [column])


def downgrade():
    for table in ("plan_decisions", "edit_lineage"):
        if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {table} LIMIT 1")):
            raise RuntimeError("Cannot discard decisions or edit history. Restore a verified backup.")
    op.drop_table("edit_lineage")
    op.drop_table("plan_decisions")
