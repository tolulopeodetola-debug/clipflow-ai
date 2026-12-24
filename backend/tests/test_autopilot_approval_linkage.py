import unittest

from unittest.mock import patch

from sqlalchemy import select

from app.models import (
    AutopilotEvent,
    ReviewDecision,
)

import test_autopilot_hold_service as fixtures


class TestAutopilotApprovalLinkage(unittest.TestCase):

    base = fixtures.TestAutopilotHoldService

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

    def linked_approval(self):

        self.db.expire_all()

        event = self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == self.lifecycle().id,
                AutopilotEvent.event == "human_approve",
            )
            .order_by(
                AutopilotEvent.state_version.desc()
            )
        ).first()

        self.assertIsNotNone(event)

        review_id = event.event_metadata.get(
            "review_decision_id"
        )

        self.assertIsNotNone(review_id)

        review = self.db.get(
            ReviewDecision,
            review_id,
        )

        self.assertIsNotNone(review)

        return event, review

    def test_01_exact_review_linkage(self):

        self.prepare()
        self.review("approve")

        event, review = self.linked_approval()

        self.assertEqual(
            review.clip_asset_id,
            self.clip.id,
        )

        self.assertEqual(
            review.decision,
            "approved",
        )

        self.assertEqual(
            review.reviewer_type,
            "human",
        )

    def test_02_approval_timestamps_match(self):

        self.prepare()
        self.review("approve")

        event, review = self.linked_approval()

        self.assertEqual(
            event.created_at,
            review.created_at,
        )

        self.assertEqual(
            self.lifecycle().approved_at,
            review.created_at,
        )

    def test_03_workspace_and_policy_linkage(self):

        self.prepare()
        self.review("approve")

        event, review = self.linked_approval()

        self.assertEqual(
            event.event_metadata["workspace_id"],
            self.workspace.id,
        )

        self.assertEqual(
            event.event_metadata["policy_id"],
            self.lifecycle().policy_id,
        )

    def test_04_hold_preserves_original_linkage(self):

        self.prepare()
        self.review("approve")

        event, review = self.linked_approval()

        original_event_id = event.id
        original_review_id = review.id

        self.hold_operation()
        self.hold_operation("release")

        event, review = self.linked_approval()

        self.assertEqual(event.id, original_event_id)
        self.assertEqual(review.id, original_review_id)

    def test_05_duplicate_approval_preserves_linkage(self):

        self.prepare()
        self.review("approve")

        before = self.count(ReviewDecision)

        event, review = self.linked_approval()

        original_id = review.id

        self.review("approve")

        event, review = self.linked_approval()

        self.assertEqual(review.id, original_id)

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_06_reapproval_creates_new_linkage(self):

        self.prepare()
        self.review("approve")

        event, review = self.linked_approval()

        original_id = review.id

        self.review("reopen")
        self.review("approve")

        event, review = self.linked_approval()

        self.assertNotEqual(review.id, original_id)

    def test_07_audit_failure_rolls_back_review(self):

        self.prepare()

        before_reviews = self.count(ReviewDecision)
        before_events = self.count(AutopilotEvent)

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError("Injected audit failure"),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Injected audit failure",
            ):
                self.review("approve")

        self.assertEqual(
            self.count(ReviewDecision),
            before_reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            before_events,
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assert_review_status("pending_review")

    def test_08_legacy_manual_review_compatible(self):

        before = self.count(ReviewDecision)

        self.review("approve")

        self.assert_review_status("approved")

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            0,
        )


if __name__ == "__main__":
    unittest.main()
