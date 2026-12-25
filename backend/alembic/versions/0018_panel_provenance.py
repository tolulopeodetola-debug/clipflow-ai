"""Bind a panel's independent review to the actual rendered file."""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = depends_on = None


def upgrade():
    op.add_column("panel_sessions", sa.Column("vision_model", sa.String(100)))
    op.add_column("panel_sessions", sa.Column("media_sha256", sa.String(64)))


def downgrade():
    op.drop_column("panel_sessions", "media_sha256")
    op.drop_column("panel_sessions", "vision_model")
