import unittest

from sqlalchemy import select

import test_autopilot_approval_service as fixtures

from app.models import (
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_hold_service import (
    AutopilotHoldError,
)


class TestApprovedReleaseIntegration(unittest.TestCase):

    base = fixtures.TestAutopilotApprovalService

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    enroll = base.enroll
    count = base.count
    lifecycle = base.lifecycle
    latest_event = base.latest_event
    prepare = base.prepare
    review = base.review
    assert_review_status = base.assert_review_status
    hold_operation = base.hold_operation
    prepare_deadline = base.prepare_deadline
    automatic_approval = base.automatic_approval

    def approval_snapshot(self):

        lifecycle = self.lifecycle()

        return (
            lifecycle.approved_at,
            lifecycle.approval_origin,
            lifecycle.score_id,
            lifecycle.policy_id,
            lifecycle.review_started_at,
            lifecycle.review_deadline_at,
            lifecycle.review_duration_minutes,
        )

    def prepare_human_hold(self):

        self.prepare()

        self.review("approve")

        self.hold_operation()

    def assert_still_held(self):

        lifecycle = self.lifecycle()

        self.assertEqual(
            lifecycle.state,
            "held",
        )

        self.assertTrue(
            lifecycle.human_hold_active
        )

        self.assert_review_status("approved")

    def test_01_automatic_approval_restored(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        before = self.approval_snapshot()

        self.hold_operation()

        result = self.hold_operation("release")

        self.assertEqual(
            result["state"],
            "approved",
        )

        self.assertEqual(
            self.lifecycle().approval_origin,
            "automation",
        )

        self.assertEqual(
            self.approval_snapshot(),
            before,
        )

        self.assert_review_status("approved")

    def test_02_automatic_release_preserves_review_history(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        before = self.count(ReviewDecision)

        self.hold_operation()

        self.hold_operation("release")

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_03_automatic_release_records_correct_event(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        self.hold_operation()

        self.hold_operation("release")

        event = self.latest_event()

        self.assertEqual(
            event.event,
            "human_release_approved",
        )

        self.assertEqual(event.actor, "human")

        self.assertEqual(
            event.previous_state,
            "held",
        )

        self.assertEqual(
            event.new_state,
            "approved",
        )

    def test_04_missing_approval_event_blocks_release(self):

        self.prepare_human_hold()

        lifecycle_id = self.lifecycle().id

        event = self.db.scalars(
            select(AutopilotEvent).where(
                AutopilotEvent.clip_autopilot_id
                == lifecycle_id,
                AutopilotEvent.event
                == "human_approve",
            )
        ).one()

        self.db.delete(event)

        self.db.commit()

        before = self.count(AutopilotEvent)

        with self.assertRaises(AutopilotHoldError):

            self.hold_operation("release")

        self.assert_still_held()

        self.assertEqual(
            self.count(AutopilotEvent),
            before,
        )

    def test_05_missing_review_decision_blocks_release(self):

        self.prepare_human_hold()

        decisions = self.db.scalars(
            select(ReviewDecision).where(
                ReviewDecision.clip_asset_id
                == self.clip.id,
            )
        ).all()

        self.assertTrue(decisions)

        for decision in decisions:

            self.db.delete(decision)

        self.db.commit()

        with self.assertRaises(AutopilotHoldError):

            self.hold_operation("release")

        self.assert_still_held()

    def test_06_mismatched_approval_origin_blocks_release(self):

        self.prepare_human_hold()

        lifecycle = self.lifecycle()

        lifecycle.approval_origin = "automation"

        self.db.commit()

        with self.assertRaises(AutopilotHoldError):

            self.hold_operation("release")

        self.assert_still_held()

    def test_07_repeated_hold_release_preserves_approval(self):

        self.prepare()

        self.review("approve")

        before = self.approval_snapshot()

        reviews = self.count(ReviewDecision)

        events = self.count(AutopilotEvent)

        for _ in range(3):

            self.hold_operation()

            self.hold_operation("release")

            self.assertEqual(
                self.approval_snapshot(),
                before,
            )

            self.assertEqual(
                self.lifecycle().state,
                "approved",
            )

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events + 6,
        )

    def test_08_restoration_does_not_authorize_publishing(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        self.hold_operation()

        result = self.hold_operation("release")

        self.assertIs(
            result["publishing_authorized"],
            False,
        )

        self.assertIs(
            result["automatic_approval_authorized"],
            False,
        )


if __name__ == "__main__":

    unittest.main()
