import unittest

from unittest.mock import patch

from fastapi import HTTPException

from sqlalchemy import select

from sqlalchemy.orm import sessionmaker

import test_autopilot_human_service as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.clip_review_service import (
    approve_clip,
    reject_clip,
    reopen_clip,
)


class TestAutopilotReviewIntegration(unittest.TestCase):

    setUp = fixtures.TestAutopilotHumanService.setUp

    make_policy = (
        fixtures.TestAutopilotHumanService.make_policy
    )

    prepare_eligible_score = (
        fixtures.TestAutopilotHumanService
        .prepare_eligible_score
    )

    enroll = fixtures.TestAutopilotHumanService.enroll

    count = fixtures.TestAutopilotHumanService.count

    intervene = (
        fixtures.TestAutopilotHumanService.intervene
    )

    lifecycle = (
        fixtures.TestAutopilotHumanService.lifecycle
    )

    latest_event = (
        fixtures.TestAutopilotHumanService.latest_event
    )

    def prepare(self):

        self.prepare_eligible_score()

        return self.enroll()

    def review(self, action, reason=None):

        functions = {
            "approve": approve_clip,
            "reject": reject_clip,
            "reopen": reopen_clip,
        }

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        factory = sessionmaker(
            bind=bind,
            autoflush=False,
            expire_on_commit=False,
        )

        with patch(
            "app.services.clip_review_service.SessionLocal",
            factory,
        ):

            return functions[action](
                clip_id,
                reason,
            )

    def assert_review_status(self, expected):

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            expected,
        )

    def test_01_atomic_manual_approval(self):

        self.prepare()

        before = self.count(ReviewDecision)

        result = self.review(
            "approve",
            "Approved by human",
        )

        self.assertTrue(result["changed"])

        self.assert_review_status("approved")

        self.assertEqual(
            self.lifecycle().state,
            "approved",
        )

        self.assertEqual(
            self.lifecycle().approval_origin,
            "human",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assertEqual(
            self.latest_event().event,
            "human_approve",
        )

    def test_02_atomic_manual_rejection(self):

        self.prepare()

        before = self.count(ReviewDecision)

        result = self.review("reject")

        self.assertTrue(result["changed"])

        self.assert_review_status("rejected")

        self.assertEqual(
            self.lifecycle().state,
            "rejected",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assertEqual(
            self.latest_event().event,
            "human_reject",
        )

    def test_03_reopen_approved_clip(self):

        self.prepare()

        self.review("approve")

        self.review("reopen")

        self.assert_review_status(
            "pending_review"
        )

        lifecycle = self.lifecycle()

        self.assertEqual(
            lifecycle.state,
            "awaiting_eligibility",
        )

        self.assertIsNone(
            lifecycle.approved_at
        )

        self.assertIsNone(
            lifecycle.approval_origin
        )

        self.assertIsNone(
            lifecycle.review_deadline_at
        )

    def test_04_reopen_rejected_clip(self):

        self.prepare()

        self.review("reject")

        self.review("reopen")

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "awaiting_eligibility",
        )

        self.assertEqual(
            self.lifecycle().blockers,
            [],
        )

    def test_05_duplicate_approval(self):

        self.prepare()

        self.review("approve")

        reviews = self.count(ReviewDecision)

        events = self.count(AutopilotEvent)

        result = self.review("approve")

        self.assertFalse(result["changed"])

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events,
        )

    def test_06_duplicate_rejection(self):

        self.prepare()

        self.review("reject")

        reviews = self.count(ReviewDecision)

        events = self.count(AutopilotEvent)

        result = self.review("reject")

        self.assertFalse(result["changed"])

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events,
        )

    def test_07_held_clip_approval_blocked(self):

        self.prepare()

        self.intervene("hold")

        before = self.count(ReviewDecision)

        with self.assertRaises(
            HTTPException
        ) as error:

            self.review("approve")

        self.assertEqual(
            error.exception.status_code,
            409,
        )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_08_held_clip_can_be_rejected(self):

        self.prepare()

        self.intervene("hold")

        self.review("reject")

        self.assert_review_status("rejected")

        self.assertEqual(
            self.lifecycle().state,
            "rejected",
        )

        self.assertFalse(
            self.lifecycle().human_hold_active
        )

    def test_09_legacy_approval_compatible(self):

        result = self.review("approve")

        self.assertTrue(result["changed"])

        self.assert_review_status("approved")

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            0,
        )

    def test_10_legacy_rejection_compatible(self):

        result = self.review("reject")

        self.assertTrue(result["changed"])

        self.assert_review_status("rejected")

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

    def test_11_legacy_reopen_compatible(self):

        self.review("approve")

        self.review("reopen")

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

    def test_12_audit_failure_rolls_back_review(self):

        self.prepare()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected audit failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected audit failure",
            ):

                self.review("approve")

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_13_review_creation_failure_rolls_back_lifecycle(self):

        self.prepare()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.clip_review_service.ReviewDecision",
            side_effect=RuntimeError(
                "Injected review failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected review failure",
            ):

                self.review("approve")

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_14_response_failure_rolls_back_everything(self):

        self.prepare()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.clip_review_service.serialize_clip",
            side_effect=RuntimeError(
                "Injected response failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected response failure",
            ):

                self.review("reject")

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_15_invalid_transition_preserves_state(self):

        self.prepare()

        with self.assertRaises(
            HTTPException
        ) as error:

            self.review("reopen")

        self.assertEqual(
            error.exception.status_code,
            409,
        )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_16_human_reason_preserved(self):

        self.prepare()

        result = self.review(
            "reject",
            "  Content not suitable  ",
        )

        self.assertEqual(
            result["review"]["reason"],
            "Content not suitable",
        )

        self.assertEqual(
            self.latest_event().reason,
            "Content not suitable",
        )

    def test_17_state_versions_are_sequential(self):

        self.prepare()

        self.review("approve")

        self.review("reopen")

        self.db.expire_all()

        events = self.db.scalars(
            select(AutopilotEvent).order_by(
                AutopilotEvent.state_version
            )
        ).all()

        self.assertEqual(
            [event.state_version for event in events],
            [2, 3, 4],
        )

        self.assertEqual(
            self.lifecycle().state_version,
            4,
        )

    def test_18_review_response_compatible(self):

        self.prepare()

        result = self.review("approve")

        self.assertEqual(
            set(result),
            {
                "changed",
                "message",
                "clip",
                "review",
            },
        )

        self.assertEqual(
            result["review"]["reviewer_type"],
            "human",
        )


if __name__ == "__main__":
    unittest.main()
