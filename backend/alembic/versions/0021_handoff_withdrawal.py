"""Retain past handoffs and enforce at most one active handoff per clip."""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = depends_on = None

KEYS = {"clip": "clip_asset_id", "lifecycle": "clip_autopilot_id"}
EXTRA = ("(event = 'human_reopen' AND actor = 'human' AND previous_state = 'queued' "
         "AND new_state = 'awaiting_eligibility')")


def transition(upgrade):
    name = "ck_autopilot_event_transition"
    checks = sa.inspect(op.get_bind()).get_check_constraints("autopilot_events")
    old = next(c["sqltext"] for c in checks if c["name"] == name)
    if not upgrade and not old.endswith(" OR " + EXTRA):
        raise RuntimeError("Unexpected withdrawal constraint")
    new = old + " OR " + EXTRA if upgrade else old.removesuffix(" OR " + EXTRA)
    with op.batch_alter_table("autopilot_events") as batch:
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, new)


def upgrade():
    transition(True)
    with op.batch_alter_table("publishing_handoffs") as batch:
        batch.add_column(sa.Column("withdrawn_at", sa.DateTime(timezone=True)))
        for key, column in KEYS.items():
            batch.drop_constraint("uq_publishing_handoff_" + key, type_="unique")
            batch.create_index("uq_active_handoff_" + key, [column], unique=True,
                               sqlite_where=sa.text("withdrawn_at IS NULL"),
                               postgresql_where=sa.text("withdrawn_at IS NULL"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM publishing_handoffs WHERE withdrawn_at IS NOT NULL LIMIT 1")):
        raise RuntimeError("Cannot discard withdrawal history. Restore a verified pre-upgrade backup.")
    transition(False)
    with op.batch_alter_table("publishing_handoffs") as batch:
        for key, column in KEYS.items():
            batch.drop_index("uq_active_handoff_" + key)
            batch.create_unique_constraint("uq_publishing_handoff_" + key, [column])
        batch.drop_column("withdrawn_at")
