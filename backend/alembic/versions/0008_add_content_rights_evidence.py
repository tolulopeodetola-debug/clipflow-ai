"""Add durable source content rights evidence.

Revision ID: 0008
Revises: 0007
"""

from alembic import op
import sqlalchemy as sa


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():

    op.create_table(
        "content_rights_evidence",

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
            "video_id",
            sa.String(36),
            nullable=False,
        ),

        sa.Column(
            "basis",
            sa.String(30),
            nullable=False,
        ),

        sa.Column(
            "evidence_reference",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "verified_by",
            sa.String(200),
            nullable=False,
        ),

        sa.Column(
            "verified_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "valid_from",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "editing_allowed",
            sa.Boolean(),
            nullable=False,
        ),

        sa.Column(
            "redistribution_allowed",
            sa.Boolean(),
            nullable=False,
        ),

        sa.Column(
            "commercial_use_allowed",
            sa.Boolean(),
            nullable=False,
        ),

        sa.Column(
            "revoked",
            sa.Boolean(),
            nullable=False,
        ),

        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.Column(
            "revocation_reason",
            sa.Text(),
            nullable=True,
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
            ["video_id"],
            ["videos.id"],
            ondelete="RESTRICT",
        ),

        sa.CheckConstraint(
            "basis IN ("
            "'owned', "
            "'licensed', "
            "'creator_permission', "
            "'public_domain', "
            "'unknown'"
            ")",
            name="ck_content_rights_basis",
        ),

        sa.CheckConstraint(
            "length(trim(evidence_reference)) "
            "BETWEEN 1 AND 2000",
            name="ck_content_rights_reference",
        ),

        sa.CheckConstraint(
            "length(trim(verified_by)) "
            "BETWEEN 1 AND 200",
            name="ck_content_rights_verifier",
        ),

        sa.CheckConstraint(
            "valid_from IS NULL "
            "OR expires_at IS NULL "
            "OR expires_at > valid_from",
            name="ck_content_rights_validity",
        ),

        sa.CheckConstraint(
            "verified_at <= created_at",
            name="ck_content_rights_verification_time",
        ),

        sa.CheckConstraint(
            "editing_allowed IN (0, 1) "
            "AND redistribution_allowed IN (0, 1) "
            "AND commercial_use_allowed IN (0, 1) "
            "AND revoked IN (0, 1)",
            name="ck_content_rights_boolean_values",
        ),

        sa.CheckConstraint(
            "("
            "revoked = false "
            "AND revoked_at IS NULL "
            "AND revocation_reason IS NULL"
            ") OR ("
            "revoked = true "
            "AND revoked_at IS NOT NULL "
            "AND revoked_at >= created_at "
            "AND revocation_reason IS NOT NULL "
            "AND length(trim(revocation_reason)) "
            "BETWEEN 1 AND 2000"
            ")",
            name="ck_content_rights_revocation",
        ),
    )

    op.create_index(
        "ix_content_rights_workspace_video",
        "content_rights_evidence",
        ["workspace_id", "video_id"],
    )

    op.create_index(
        "ix_content_rights_video_created",
        "content_rights_evidence",
        ["video_id", "created_at"],
    )


def downgrade():

    connection = op.get_bind()

    count = connection.execute(
        sa.text(
            "SELECT COUNT(*) "
            "FROM content_rights_evidence"
        )
    ).scalar_one()

    if count:

        raise RuntimeError(
            "Cannot downgrade migration 0008: "
            "persisted content rights evidence exists. "
            "Authorization history must be preserved."
        )

    op.drop_index(
        "ix_content_rights_video_created",
        table_name="content_rights_evidence",
    )

    op.drop_index(
        "ix_content_rights_workspace_video",
        table_name="content_rights_evidence",
    )

    op.drop_table("content_rights_evidence")
