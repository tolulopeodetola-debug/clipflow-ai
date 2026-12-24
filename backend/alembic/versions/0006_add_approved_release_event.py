"""Add approved hold restoration event.

Revision ID: 0006
Revises: 0005
"""

from alembic import op
import sqlalchemy as sa


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


OLD_EVENT = "event IN ('eligibility_passed', 'eligibility_failed', 'reevaluate', 'human_hold', 'human_release', 'human_reject', 'human_reopen', 'human_approve', 'automatic_approve', 'request_handoff', 'handoff_completed', 'handoff_cancelled')"

NEW_EVENT = "event IN ('eligibility_passed', 'eligibility_failed', 'reevaluate', 'human_hold', 'human_release', 'human_release_approved', 'human_reject', 'human_reopen', 'human_approve', 'automatic_approve', 'request_handoff', 'handoff_completed', 'handoff_cancelled')"

OLD_TRANSITION = "(event = 'eligibility_passed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked') AND new_state = 'pending_review') OR (event = 'eligibility_failed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'blocked') OR (event = 'reevaluate' AND actor = 'system' AND previous_state IN ('blocked') AND new_state = 'awaiting_eligibility') OR (event = 'human_hold' AND actor = 'human' AND previous_state IN ('approved', 'awaiting_eligibility', 'blocked', 'handoff_pending', 'pending_review') AND new_state = 'held') OR (event = 'human_release' AND actor = 'human' AND previous_state IN ('held') AND new_state = 'awaiting_eligibility') OR (event = 'human_reject' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'held', 'pending_review') AND new_state = 'rejected') OR (event = 'human_reopen' AND actor = 'human' AND previous_state IN ('approved', 'handoff_pending', 'rejected') AND new_state = 'awaiting_eligibility') OR (event = 'human_approve' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'approved') OR (event = 'automatic_approve' AND actor = 'automation' AND previous_state IN ('pending_review') AND new_state = 'approved') OR (event = 'request_handoff' AND actor = 'system' AND previous_state IN ('approved') AND new_state = 'handoff_pending') OR (event = 'handoff_completed' AND actor = 'system' AND previous_state IN ('handoff_pending', 'queued') AND new_state = 'queued') OR (event = 'handoff_cancelled' AND actor = 'system' AND previous_state IN ('handoff_pending') AND new_state = 'approved')"

NEW_TRANSITION = "(event = 'eligibility_passed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked') AND new_state = 'pending_review') OR (event = 'eligibility_failed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'blocked') OR (event = 'reevaluate' AND actor = 'system' AND previous_state IN ('blocked') AND new_state = 'awaiting_eligibility') OR (event = 'human_hold' AND actor = 'human' AND previous_state IN ('approved', 'awaiting_eligibility', 'blocked', 'handoff_pending', 'pending_review') AND new_state = 'held') OR (event = 'human_release' AND actor = 'human' AND previous_state IN ('held') AND new_state = 'awaiting_eligibility') OR (event = 'human_reject' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'held', 'pending_review') AND new_state = 'rejected') OR (event = 'human_reopen' AND actor = 'human' AND previous_state IN ('approved', 'handoff_pending', 'rejected') AND new_state = 'awaiting_eligibility') OR (event = 'human_approve' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'approved') OR (event = 'automatic_approve' AND actor = 'automation' AND previous_state IN ('pending_review') AND new_state = 'approved') OR (event = 'request_handoff' AND actor = 'system' AND previous_state IN ('approved') AND new_state = 'handoff_pending') OR (event = 'handoff_completed' AND actor = 'system' AND previous_state IN ('handoff_pending', 'queued') AND new_state = 'queued') OR (event = 'handoff_cancelled' AND actor = 'system' AND previous_state IN ('handoff_pending') AND new_state = 'approved') OR (event = 'human_release_approved' AND actor = 'human' AND previous_state IN ('held') AND new_state = 'approved')"


def replace_constraints(event_sql, transition_sql):

    with op.batch_alter_table(
        "autopilot_events",
        schema=None,
    ) as batch_op:

        batch_op.drop_constraint(
            "ck_autopilot_event_event",
            type_="check",
        )

        batch_op.drop_constraint(
            "ck_autopilot_event_transition",
            type_="check",
        )

        batch_op.create_check_constraint(
            "ck_autopilot_event_event",
            event_sql,
        )

        batch_op.create_check_constraint(
            "ck_autopilot_event_transition",
            transition_sql,
        )


def upgrade():

    replace_constraints(
        NEW_EVENT,
        NEW_TRANSITION,
    )


def downgrade():

    connection = op.get_bind()

    count = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM autopilot_events "
            "WHERE event = :event"
        ),
        {"event": "human_release_approved"},
    ).scalar_one()

    if count:

        raise RuntimeError(
            "Cannot downgrade: approved restoration "
            "audit events exist. Preserve audit history."
        )

    replace_constraints(
        OLD_EVENT,
        OLD_TRANSITION,
    )
