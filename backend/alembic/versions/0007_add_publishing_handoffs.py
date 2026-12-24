"""Add durable publishing handoff persistence."""

from alembic import op
import sqlalchemy as sa


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():

    op.create_table(
        "publishing_handoffs",

        sa.Column(
            "id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "workspace_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "clip_asset_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "clip_autopilot_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "policy_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "score_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "review_decision_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "approval_event_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "approval_origin",
            sa.String(20),
            nullable=False,
        ),

        sa.Column(
            "approved_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "lifecycle_version",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "policy_snapshot",
            sa.JSON(none_as_null=True),
            nullable=False,
        ),

        sa.Column(
            "readiness_snapshot",
            sa.JSON(none_as_null=True),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["clip_asset_id"],
            ["clip_assets.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["clip_autopilot_id"],
            ["clip_autopilots.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["autopilot_policies.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["score_id"],
            ["clip_scores.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["review_decision_id"],
            ["review_decisions.id"],
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["approval_event_id"],
            ["autopilot_events.id"],
            ondelete="RESTRICT",
        ),

        sa.UniqueConstraint(
            "clip_asset_id",
            name="uq_publishing_handoff_clip",
        ),

        sa.UniqueConstraint(
            "clip_autopilot_id",
            name="uq_publishing_handoff_lifecycle",
        ),

        sa.UniqueConstraint(
            "review_decision_id",
            name="uq_publishing_handoff_review",
        ),

        sa.UniqueConstraint(
            "approval_event_id",
            name="uq_publishing_handoff_approval_event",
        ),

        sa.CheckConstraint(
            "approval_origin IN ('human', 'automation')",
            name="ck_publishing_handoff_approval_origin",
        ),

        sa.CheckConstraint(
            "lifecycle_version >= 2",
            name="ck_publishing_handoff_lifecycle_version",
        ),

        sa.CheckConstraint(
            "created_at >= approved_at",
            name="ck_publishing_handoff_timestamp_order",
        ),
    )

    op.create_index(
        "ix_publishing_handoff_workspace_created",
        "publishing_handoffs",
        ["workspace_id", "created_at"],
    )

    op.create_index(
        "ix_publishing_handoff_policy_created",
        "publishing_handoffs",
        ["policy_id", "created_at"],
    )


def downgrade():

    connection = op.get_bind()

    count = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM publishing_handoffs"
        )
    ).scalar_one()

    if count:

        raise RuntimeError(
            "Cannot downgrade migration 0007 while "
            "publishing handoff records exist."
        )

    op.drop_index(
        "ix_publishing_handoff_policy_created",
        table_name="publishing_handoffs",
    )

    op.drop_index(
        "ix_publishing_handoff_workspace_created",
        table_name="publishing_handoffs",
    )

    op.drop_table("publishing_handoffs")
