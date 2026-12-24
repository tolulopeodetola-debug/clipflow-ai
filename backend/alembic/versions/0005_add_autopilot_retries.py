"""Add persistent autopilot retry records.

Revision ID: 0005
Revises: 0004
"""

from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():

    op.create_table(
        "autopilot_retries",

        sa.Column(
            "id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "clip_asset_id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "policy_id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "action",
            sa.String(length=30),
            nullable=False,
        ),

        sa.Column(
            "last_outcome",
            sa.String(length=20),
            nullable=False,
        ),

        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "last_attempted_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "next_retry_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "last_error",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.ForeignKeyConstraint(
            ["clip_asset_id"],
            ["clip_assets.id"],
            ondelete="CASCADE",
        ),

        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["autopilot_policies.id"],
            ondelete="CASCADE",
        ),

        sa.UniqueConstraint(
            "clip_asset_id",
            "policy_id",
            "action",
            name="uq_autopilot_retry_identity",
        ),

        sa.CheckConstraint(
            "action IN ('enroll', 'automatic_approve')",
            name="ck_autopilot_retry_action",
        ),

        sa.CheckConstraint(
            "last_outcome IN ('blocked', 'failed')",
            name="ck_autopilot_retry_outcome",
        ),

        sa.CheckConstraint(
            "consecutive_failures >= 1",
            name="ck_autopilot_retry_failures",
        ),

        sa.CheckConstraint(
            "next_retry_at > last_attempted_at",
            name="ck_autopilot_retry_timestamp_order",
        ),

        sa.CheckConstraint(
            "length(last_error) <= 1000",
            name="ck_autopilot_retry_error_length",
        ),
    )

    op.create_index(
        "ix_autopilot_retry_next_retry_at",
        "autopilot_retries",
        ["next_retry_at"],
    )

    op.create_index(
        "ix_autopilot_retry_policy_action",
        "autopilot_retries",
        ["policy_id", "action"],
    )


def downgrade():

    op.drop_index(
        "ix_autopilot_retry_policy_action",
        table_name="autopilot_retries",
    )

    op.drop_index(
        "ix_autopilot_retry_next_retry_at",
        table_name="autopilot_retries",
    )

    op.drop_table("autopilot_retries")
