"""Preserve the fingerprint at submission. Never infer historical media."""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = depends_on = None


def upgrade():
    op.add_column("delivery_events", sa.Column("media_sha256", sa.String(64)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM delivery_events WHERE media_sha256 IS NOT NULL LIMIT 1")):
        raise RuntimeError("Cannot discard delivery evidence. Restore a verified backup.")
    op.drop_column("delivery_events", "media_sha256")
