import unittest

from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import select

import test_autopilot_review_integration as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_deadline_service import (
    AutopilotDeadlineError,
)


class TestAutopilotReenrollment(unittest.TestCase):

    base = fixtures.TestAutopilotReviewIntegration

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    enroll = base.enroll
    count = base.count
    intervene = base.intervene
    lifecycle = base.lifecycle
    latest_event = base.latest_event
    prepare = base.prepare
    review = base.review
    assert_review_status = base.assert_review_status

    def test_01_release_allows_reenrollment(self):

        first = self.prepare()

        self.intervene("hold")

        self.intervene("release")

        second = self.enroll()

        self.assertEqual(
            second["state"],
            "pending_review",
        )

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            1,
        )

    def test_02_reopen_rejected_allows_reenrollment(self):

        first = self.prepare()

        self.review("reject")

        self.review("reopen")

        second = self.enroll()

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            second["state"],
            "pending_review",
        )

        self.assert_review_status(
            "pending_review"
        )

    def test_03_reopen_approved_allows_reenrollment(self):

        first = self.prepare()

        self.review("approve")

        self.review("reopen")

        second = self.enroll()

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            second["state"],
            "pending_review",
        )

        self.assertIsNone(
            self.lifecycle().approved_at
        )

        self.assertIsNone(
            self.lifecycle().approval_origin
        )

    def test_04_reenrollment_creates_fresh_window(self):

        first = self.prepare()

        self.intervene("hold")

        self.intervene("release")

        second = self.enroll()

        first_start = datetime.fromisoformat(
            first["review_started_at"]
        )

        second_start = datetime.fromisoformat(
            second["review_started_at"]
        )

        second_deadline = datetime.fromisoformat(
            second["review_deadline_at"]
        )

        self.assertGreater(
            second_start,
            first_start,
        )

        self.assertEqual(
            second_deadline - second_start,
            timedelta(minutes=30),
        )

    def test_05_state_versions_remain_sequential(self):

        self.prepare()

        self.intervene("hold")

        self.intervene("release")

        self.enroll()

        self.db.expire_all()

        events = self.db.scalars(
            select(AutopilotEvent).order_by(
                AutopilotEvent.state_version
            )
        ).all()

        self.assertEqual(
            [event.state_version for event in events],
            [2, 3, 4, 5],
        )

        self.assertEqual(
            [event.event for event in events],
            [
                "eligibility_passed",
                "human_hold",
                "human_release",
                "eligibility_passed",
            ],
        )

        self.assertEqual(
            self.lifecycle().state_version,
            5,
        )

    def test_06_duplicate_reenrollment_preserves_deadline(self):

        self.prepare()

        self.intervene("hold")

        self.intervene("release")

        first = self.enroll()

        second = self.enroll()

        self.assertFalse(second["created"])

        self.assertEqual(
            first["review_deadline_at"],
            second["review_deadline_at"],
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            4,
        )

    def test_07_held_clip_cannot_reenroll(self):

        self.prepare()

        self.intervene("hold")

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

    def test_08_rejected_clip_cannot_reenroll(self):

        self.prepare()

        self.review("reject")

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.lifecycle().state,
            "rejected",
        )

    def test_09_released_clip_requires_valid_score(self):

        self.prepare()

        self.intervene("hold")

        self.intervene("release")

        self.score.overall_score = 99

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.lifecycle().state,
            "awaiting_eligibility",
        )

        self.assertIsNone(
            self.lifecycle().review_deadline_at
        )

    def test_10_reenrollment_failure_rolls_back(self):

        self.prepare()

        self.intervene("hold")

        self.intervene("release")

        with patch(
            "app.services.autopilot_deadline_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected reenrollment failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected reenrollment failure",
            ):

                self.enroll()

        lifecycle = self.lifecycle()

        self.assertEqual(
            lifecycle.state,
            "awaiting_eligibility",
        )

        self.assertEqual(
            lifecycle.state_version,
            4,
        )

        self.assertIsNone(
            lifecycle.review_deadline_at
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            3,
        )

    def test_11_reenrollment_does_not_approve(self):

        self.prepare()

        self.intervene("hold")

        self.intervene("release")

        before = self.count(ReviewDecision)

        result = self.enroll()

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_12_repeated_review_cycles(self):

        first = self.prepare()

        for _ in range(3):

            self.intervene("hold")

            self.intervene("release")

            result = self.enroll()

            self.assertEqual(
                result["lifecycle_id"],
                first["lifecycle_id"],
            )

        self.assertEqual(
            self.count(ClipAutopilot),
            1,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            10,
        )

        self.assertEqual(
            self.lifecycle().state_version,
            11,
        )


if __name__ == "__main__":
    unittest.main()
