"""Add source import provenance without modifying existing video rows."""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "source_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("video_id", sa.String(36), sa.ForeignKey("videos.id", ondelete="SET NULL")),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(24), nullable=False),
        sa.Column("platform", sa.String(40)),
        sa.Column("identity", sa.String(512)),
        sa.Column("creator", sa.String(200)),
        sa.Column("niche", sa.String(200)),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("detail", sa.String(300), nullable=False),
        sa.Column("duplicate_of", sa.String(36), sa.ForeignKey("source_entries.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for name, columns in [("identity", ["identity"]), ("video", ["video_id"]),
                          ("batch", ["batch_id", "row_number"])]:
        op.create_index("ix_sources_" + name, "source_entries", ["workspace_id", *columns])


def downgrade():
    op.drop_table("source_entries")
