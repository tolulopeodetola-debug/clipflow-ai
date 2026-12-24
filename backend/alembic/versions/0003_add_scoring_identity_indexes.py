"""Add scoring identity indexes."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():

    op.create_index(
        "uq_clip_scores_preliminary_identity",
        "clip_scores",
        ["candidate_id", "policy_id"],
        unique=True,
        sqlite_where=sa.text(
            "scoring_stage = 'preliminary'"
        ),
        postgresql_where=sa.text(
            "scoring_stage = 'preliminary'"
        ),
    )

    op.create_index(
        "uq_clip_scores_final_identity",
        "clip_scores",
        ["clip_asset_id", "policy_id"],
        unique=True,
        sqlite_where=sa.text(
            "scoring_stage = 'final'"
        ),
        postgresql_where=sa.text(
            "scoring_stage = 'final'"
        ),
    )


def downgrade():

    op.drop_index(
        "uq_clip_scores_final_identity",
        table_name="clip_scores",
    )

    op.drop_index(
        "uq_clip_scores_preliminary_identity",
        table_name="clip_scores",
    )
