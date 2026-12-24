import unittest

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from fastapi import HTTPException

import test_autopilot_hold_service as fixtures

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
    enroll_clip_for_review,
)


class TestAutopilotHumanResilience(unittest.TestCase):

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

    def concurrent_operations(self, actions):

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        barrier = Barrier(len(actions))

        def execute(action):

            with Session(bind=bind) as session:

                barrier.wait(timeout=10)

                try:

                    if action == "enroll":

                        result = enroll_clip_for_review(
                            session,
                            workspace_id=workspace_id,
                            clip_asset_id=clip_id,
                        )

                    else:

                        result = apply_clip_hold(
                            session,
                            workspace_id=workspace_id,
                            clip_asset_id=clip_id,
                            action=action,
                        )

                    return ("success", result)

                except (
                    AutopilotHoldError,
                    AutopilotDeadlineError,
                ) as exc:

                    return ("blocked", str(exc))

        with ThreadPoolExecutor(
            max_workers=len(actions)
        ) as executor:

            futures = [
                executor.submit(execute, action)
                for action in actions
            ]

            return [
                future.result(timeout=20)
                for future in futures
            ]

    def assert_sequential_history(self):

        self.db.expire_all()

        events = self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == self.lifecycle().id
            )
            .order_by(
                AutopilotEvent.state_version
            )
        ).all()

        versions = [
            event.state_version
            for event in events
        ]

        self.assertEqual(
            versions,
            list(range(2, len(events) + 2)),
        )

        for previous, current in zip(
            events,
            events[1:],
        ):

            self.assertEqual(
                previous.new_state,
                current.previous_state,
            )

        self.assertEqual(
            events[-1].new_state,
            self.lifecycle().state,
        )

        self.assertEqual(
            events[-1].state_version,
            self.lifecycle().state_version,
        )

    def test_01_concurrent_initial_holds(self):

        self.prepare_eligible_score()

        results = self.concurrent_operations(
            ["hold"] * 4
        )

        self.assertTrue(
            all(status == "success"
                for status, _ in results)
        )

        self.assertEqual(
            sum(
                result["changed"]
                for _, result in results
            ),
            1,
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

        self.assertEqual(
            self.lifecycle().state, "held"
        )

        self.assert_sequential_history()

    def test_02_concurrent_pending_holds(self):

        self.prepare()

        results = self.concurrent_operations(
            ["hold"] * 4
        )

        self.assertTrue(
            all(status == "success"
                for status, _ in results)
        )

        self.assertEqual(
            self.count(AutopilotEvent), 2
        )

        self.assertTrue(
            self.lifecycle().human_hold_active
        )

        self.assert_sequential_history()

    def test_03_hold_races_initial_enrollment(self):

        self.prepare_eligible_score()

        results = self.concurrent_operations(
            ["hold", "enroll"]
        )

        self.assertEqual(
            results[0][0], "success"
        )

        self.assertEqual(
            self.lifecycle().state, "held"
        )

        self.assertTrue(
            self.lifecycle().human_hold_active
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assert_review_status(
            "pending_review"
        )

        self.assert_sequential_history()

    def test_04_concurrent_releases(self):

        self.prepare()

        self.hold_operation()

        results = self.concurrent_operations(
            ["release"] * 4
        )

        self.assertEqual(
            sum(
                status == "success"
                for status, _ in results
            ),
            1,
        )

        self.assertEqual(
            self.lifecycle().state,
            "awaiting_eligibility",
        )

        self.assertEqual(
            self.count(AutopilotEvent), 3
        )

        self.assert_sequential_history()

    def test_05_release_races_enrollment(self):

        self.prepare()

        self.hold_operation()

        self.concurrent_operations(
            ["release", "enroll"]
        )

        lifecycle = self.lifecycle()

        self.assertIn(
            lifecycle.state,
            {
                "awaiting_eligibility",
                "pending_review",
            },
        )

        self.assertFalse(
            lifecycle.human_hold_active
        )

        self.enroll()

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(AutopilotEvent), 4
        )

        self.assert_sequential_history()

    def test_06_concurrent_hold_and_release(self):

        self.prepare()

        self.hold_operation()

        self.concurrent_operations(
            ["hold", "release"]
        )

        lifecycle = self.lifecycle()

        self.assertIn(
            lifecycle.state,
            {
                "held",
                "awaiting_eligibility",
            },
        )

        self.assertEqual(
            lifecycle.human_hold_active,
            lifecycle.state == "held",
        )

        self.assert_sequential_history()

    def test_07_hold_survives_new_session(self):

        self.prepare()

        self.hold_operation()

        bind = self.db.get_bind()

        clip_id = self.clip.id

        self.db.commit()

        with Session(bind=bind) as session:

            lifecycle = session.scalars(
                select(ClipAutopilot).where(
                    ClipAutopilot.clip_asset_id
                    == clip_id
                )
            ).one()

            self.assertEqual(
                lifecycle.state, "held"
            )

            self.assertTrue(
                lifecycle.human_hold_active
            )

            self.assertIsNotNone(
                lifecycle.held_at
            )

    def test_08_repeated_holds_preserve_original_reason(self):

        self.prepare()

        self.hold_operation(
            reason="Original hold"
        )

        original = self.lifecycle().held_at

        result = self.hold_operation(
            reason="Repeated hold"
        )

        self.assertFalse(
            result["changed"]
        )

        self.assertEqual(
            self.lifecycle().held_at,
            original,
        )

        self.assertEqual(
            self.lifecycle().hold_reason,
            "Original hold",
        )

    def test_09_rejected_clip_cannot_be_released(self):

        self.prepare()

        self.hold_operation()

        self.review("reject")

        before = self.count(AutopilotEvent)

        with self.assertRaises(
            AutopilotHoldError
        ):

            self.hold_operation("release")

        self.assertEqual(
            self.lifecycle().state,
            "rejected",
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            before,
        )

    def test_10_held_clip_cannot_be_approved(self):

        self.prepare()

        self.hold_operation()

        before = self.count(ReviewDecision)

        with self.assertRaises(
            HTTPException
        ) as error:

            self.review("approve")

        self.assertEqual(
            error.exception.status_code,
            409,
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

    def test_11_failed_hold_can_be_retried(self):

        self.prepare()

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected failure"
            ),
        ):

            with self.assertRaises(
                RuntimeError
            ):

                self.hold_operation()

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.hold_operation()

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

        self.assert_sequential_history()

    def test_12_concurrent_operations_preserve_review_history(self):

        self.prepare_eligible_score()

        before = self.count(ReviewDecision)

        self.concurrent_operations(
            ["hold", "enroll", "hold", "enroll"]
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

        self.assert_sequential_history()

    def test_13_active_transaction_rejected(self):

        self.prepare()

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            session.begin()

            with self.assertRaises(
                AutopilotHoldError
            ):

                apply_clip_hold(
                    session,
                    workspace_id=workspace_id,
                    clip_asset_id=clip_id,
                    action="hold",
                )

            session.rollback()

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

    def test_14_approved_release_preserves_history(self):

        self.prepare()

        self.review("approve")

        approved_at = self.lifecycle().approved_at

        before = self.count(ReviewDecision)

        self.hold_operation()

        self.hold_operation("release")

        self.assertEqual(
            self.lifecycle().approved_at,
            approved_at,
        )

        self.assertEqual(
            self.lifecycle().approval_origin,
            "human",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assert_review_status("approved")

        self.assert_sequential_history()


if __name__ == "__main__":
    unittest.main()
