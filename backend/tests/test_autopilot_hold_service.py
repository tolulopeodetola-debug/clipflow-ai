import unittest

from unittest.mock import patch

from sqlalchemy.orm import Session

import test_autopilot_reenrollment as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_hold_service import (
    AutopilotHoldError,
    apply_clip_hold,
)

from app.services.autopilot_deadline_service import (
    AutopilotDeadlineError,
)


class TestAutopilotHoldService(unittest.TestCase):

    base = fixtures.TestAutopilotReenrollment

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

    def hold_operation(
        self,
        action="hold",
        reason=None,
        workspace_id=None,
    ):

        workspace_id = (
            workspace_id or self.workspace.id
        )

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            return apply_clip_hold(
                session,
                workspace_id=workspace_id,
                clip_asset_id=clip_id,
                action=action,
                reason=reason,
            )

    def test_01_hold_before_enrollment(self):

        self.prepare_eligible_score()

        result = self.hold_operation(
            reason="Review later"
        )

        self.assertEqual(
            result["state"], "held"
        )

        self.assertTrue(
            result["human_hold_active"]
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

        self.assertIsNone(
            self.lifecycle().score_id
        )

        self.assertIsNone(
            self.lifecycle().review_deadline_at
        )

    def test_02_hold_does_not_require_passing_score(self):

        self.prepare_eligible_score(value=50)

        result = self.hold_operation()

        self.assertEqual(
            result["state"], "held"
        )

    def test_03_hold_without_eligible_score(self):

        self.make_policy()

        result = self.hold_operation()

        self.assertTrue(
            result["human_hold_active"]
        )

    def test_04_hold_blocks_initial_enrollment(self):

        self.prepare_eligible_score()

        self.hold_operation()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.lifecycle().state, "held"
        )

    def test_05_release_before_initial_enrollment(self):

        self.prepare_eligible_score()

        first = self.hold_operation()

        released = self.hold_operation(
            "release"
        )

        self.assertEqual(
            released["state"],
            "awaiting_eligibility",
        )

        result = self.enroll()

        self.assertEqual(
            result["state"], "pending_review"
        )

        self.assertEqual(
            result["lifecycle_id"],
            first["lifecycle_id"],
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 3
        )

    def test_06_hold_during_pending_review(self):

        self.prepare()

        result = self.hold_operation()

        self.assertEqual(
            result["state"], "held"
        )

        self.assert_review_status(
            "pending_review"
        )

    def test_07_release_during_pending_review(self):

        first = self.prepare()

        self.hold_operation()

        self.hold_operation("release")

        second = self.enroll()

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            second["state"], "pending_review"
        )

        self.assertEqual(
            self.count(AutopilotEvent), 4
        )

    def test_08_duplicate_hold_is_idempotent(self):

        self.prepare_eligible_score()

        first = self.hold_operation()

        second = self.hold_operation()

        self.assertTrue(first["changed"])

        self.assertFalse(second["changed"])

        self.assertEqual(
            first["state_version"],
            second["state_version"],
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_09_release_without_hold_rejected(self):

        self.prepare_eligible_score()

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation("release")

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

    def test_10_missing_policy_rejected(self):

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation()

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

    def test_11_cross_workspace_rejected(self):

        self.prepare_eligible_score()

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation(
                workspace_id=(
                    "00000000-0000-0000-0000-000000000000"
                ),
            )

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

    def test_12_rejected_clip_protected(self):

        self.prepare_eligible_score()

        self.clip.review_status = "rejected"

        self.db.commit()

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation()

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

    def test_13_initial_hold_failure_rolls_back(self):

        self.prepare_eligible_score()

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected hold failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected hold failure",
            ):

                self.hold_operation()

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

        self.assertEqual(
            self.count(AutopilotEvent), 0
        )

    def test_14_release_failure_preserves_hold(self):

        self.prepare_eligible_score()

        self.hold_operation()

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected release failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected release failure",
            ):

                self.hold_operation("release")

        self.assertEqual(
            self.lifecycle().state, "held"
        )

        self.assertTrue(
            self.lifecycle().human_hold_active
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_15_review_history_unchanged(self):

        self.prepare_eligible_score()

        before = self.count(ReviewDecision)

        self.hold_operation()

        self.hold_operation("release")

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assert_review_status(
            "pending_review"
        )

    def test_16_no_publishing_authorization(self):

        self.prepare_eligible_score()

        result = self.hold_operation()

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

    def test_17_hold_preserves_existing_approval(self):

        self.prepare()

        self.review("approve")

        approved_at = self.lifecycle().approved_at

        result = self.hold_operation()

        self.assertEqual(
            result["state"], "held"
        )

        self.assertEqual(
            self.lifecycle().approved_at,
            approved_at,
        )

        self.assertEqual(
            self.lifecycle().approval_origin,
            "human",
        )

        self.assert_review_status("approved")

    def test_18_approved_release_preserves_approval(self):

        self.prepare()

        self.review("approve")

        approved_at = self.lifecycle().approved_at

        self.hold_operation()

        result = self.hold_operation("release")

        self.assertEqual(
            result["state"],
            "approved",
        )

        self.assertFalse(
            result["human_hold_active"]
        )

        self.assertEqual(
            self.lifecycle().approved_at,
            approved_at,
        )

        self.assertEqual(
            self.lifecycle().approval_origin,
            "human",
        )

        self.assert_review_status("approved")

    def test_19_approved_release_preserves_review_history(self):

        self.prepare()

        self.review("approve")

        before = self.count(ReviewDecision)

        self.hold_operation()

        self.hold_operation("release")

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_20_approved_release_preserves_review_window(self):

        self.prepare()

        self.review("approve")

        lifecycle = self.lifecycle()

        before = (
            lifecycle.review_started_at,
            lifecycle.review_deadline_at,
            lifecycle.review_duration_minutes,
            lifecycle.score_id,
        )

        self.assertIsNotNone(before[1])

        self.hold_operation()

        self.hold_operation("release")

        lifecycle = self.lifecycle()

        after = (
            lifecycle.review_started_at,
            lifecycle.review_deadline_at,
            lifecycle.review_duration_minutes,
            lifecycle.score_id,
        )

        self.assertEqual(before, after)

        self.assertEqual(
            lifecycle.state,
            "approved",
        )

    def test_21_approved_release_records_valid_event(self):

        self.prepare()

        self.review("approve")

        self.hold_operation()

        self.hold_operation("release")

        event = self.latest_event()

        self.assertEqual(
            event.previous_state,
            "held",
        )

        self.assertEqual(
            event.new_state,
            "approved",
        )

        self.assertEqual(
            event.event,
            "human_release_approved",
        )

        self.assertEqual(
            event.state_version,
            5,
        )

    def test_22_approved_release_cannot_restart_timer(self):

        self.prepare()

        self.review("approve")

        original_deadline = (
            self.lifecycle().review_deadline_at
        )

        self.hold_operation()

        self.hold_operation("release")

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_review_status("approved")

        self.assertEqual(
            self.lifecycle().review_deadline_at,
            original_deadline,
        )

    def test_23_approved_release_requires_approval_record(self):

        self.prepare()

        self.review("approve")

        self.hold_operation()

        lifecycle = self.lifecycle()

        lifecycle.approved_at = None

        lifecycle.approval_origin = None

        self.db.commit()

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation("release")

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

    def test_24_approved_release_failure_rolls_back(self):

        self.prepare()

        self.review("approve")

        approved_at = self.lifecycle().approved_at

        self.hold_operation()

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected approved release failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected approved release failure",
            ):

                self.hold_operation("release")

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

        self.assertTrue(
            self.lifecycle().human_hold_active
        )

        self.assertEqual(
            self.lifecycle().approved_at,
            approved_at,
        )

    def test_25_approved_release_does_not_authorize_publishing(self):

        self.prepare()

        self.review("approve")

        self.hold_operation()

        result = self.hold_operation("release")

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assertFalse(
            result["automatic_approval_authorized"]
        )



if __name__ == "__main__":
    unittest.main()
