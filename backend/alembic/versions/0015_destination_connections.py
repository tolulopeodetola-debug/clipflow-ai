"""Add destination_connections table for non-secret provider bindings and brand handles."""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "destination_connections",
        sa.Column("destination_id", sa.String(36), sa.ForeignKey("destinations.id"), primary_key=True),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="disconnected"),
        sa.Column("external_account_id", sa.String(200)),
        sa.Column("credential_ref", sa.String(255)),
        sa.Column("granted_scopes_json", sa.JSON(), nullable=False),
        sa.Column("brand_handle", sa.String(100)),
        sa.Column("last_verified_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(300)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('disconnected','connected','revoked','error')",
            name="ck_dest_conn_status",
        ),
    )
    op.create_index(
        "ix_destination_connections_workspace_id",
        "destination_connections",
        ["workspace_id"],
    )


def downgrade():
    op.drop_table("destination_connections")
