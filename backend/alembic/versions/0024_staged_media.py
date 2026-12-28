"""Bind URL-based submissions to confirmed staged objects without saving signed URLs."""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = depends_on = None


def upgrade():
    op.create_table("staged_media",
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("export_plans.id"), primary_key=True),
        sa.Column("media_sha256", sa.String(64), nullable=False),
        sa.Column("location_hash", sa.String(64), nullable=False),
        sa.Column("object_key", sa.String(256), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM staged_media LIMIT 1")):
        raise RuntimeError("Cannot discard staging receipts. Restore a verified backup.")
    op.drop_table("staged_media")
