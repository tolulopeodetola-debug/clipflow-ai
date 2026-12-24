"""Record delivery attempts and reconciliation separately from manual plans."""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "delivery_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("export_plans.id"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retry_after", sa.DateTime(timezone=True)),
        sa.Column("remote_id", sa.String(200)),
        sa.UniqueConstraint("plan_id", "sequence", name="uq_delivery_sequence"),
    )


def downgrade():
    op.drop_table("delivery_events")
