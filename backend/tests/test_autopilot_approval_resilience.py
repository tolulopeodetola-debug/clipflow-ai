import unittest

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from fastapi import HTTPException

from sqlalchemy import select
from sqlalchemy.orm import Session

import test_autopilot_approval_service as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    AutopilotPolicy,
    ReviewDecision,
)

from app.services.autopilot_approval_service import (
    AutopilotApprovalError,
    automatically_approve_clip,
)

from app.services.autopilot_hold_service import (
    AutopilotHoldError,
    apply_clip_hold,
)

from app.services.clip_review_service import (
    approve_clip,
    reject_clip,
)


class TestAutopilotApprovalResilience(unittest.TestCase):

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

    def concurrent_operations(self, actions, now):

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        barrier = Barrier(len(actions))

        def session_factory():

            return Session(bind=bind)

        def execute(action):

            barrier.wait(timeout=10)

            try:

                if action == "human_approve":

                    result = approve_clip(clip_id)

                elif action == "human_reject":

                    result = reject_clip(clip_id)

                else:

                    with Session(bind=bind) as session:

                        if action == "automatic":

                            result = automatically_approve_clip(
                                session,
                                workspace_id=workspace_id,
                                clip_asset_id=clip_id,
                            )

                        elif action == "hold":

                            result = apply_clip_hold(
                                session,
                                workspace_id=workspace_id,
                                clip_asset_id=clip_id,
                                action="hold",
                            )

                        else:

                            raise AssertionError(
                                "Unknown test operation."
                            )

                return ("success", result)

            except (
                AutopilotApprovalError,
                AutopilotHoldError,
                HTTPException,
            ) as exc:

                return ("blocked", str(exc))

        with patch(
            "app.services.autopilot_approval_service.utc_now",
            return_value=now,
        ), patch(
            "app.services.clip_review_service.SessionLocal",
            side_effect=session_factory,
        ):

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

        lifecycle = self.lifecycle()

        events = self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == lifecycle.id
            )
            .order_by(
                AutopilotEvent.state_version
            )
        ).all()

        self.assertEqual(
            [event.state_version for event in events],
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
            lifecycle.state,
        )

        self.assertEqual(
            events[-1].state_version,
            lifecycle.state_version,
        )

    def update_configuration(self, **overrides):

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        configuration = dict(
            policy.configuration
        )

        configuration.update(overrides)

        policy.configuration = configuration

        self.db.commit()

    def test_01_concurrent_automatic_approvals(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        results = self.concurrent_operations(
            ["automatic"] * 4,
            deadline,
        )

        self.assertTrue(
            all(
                status == "success"
                for status, _ in results
            )
        )

        self.assertEqual(
            sum(
                result["changed"]
                for _, result in results
            ),
            1,
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assertEqual(
            self.count(AutopilotEvent), 2
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assert_review_status("approved")

        self.assert_sequential_history()

    def test_02_human_and_automatic_approval_race(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        self.concurrent_operations(
            ["human_approve", "automatic"],
            deadline,
        )

        self.assert_review_status("approved")

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assertIn(
            self.lifecycle().approval_origin,
            {"human", "automation"},
        )

        self.assertEqual(
            self.count(AutopilotEvent), 2
        )

        self.assert_sequential_history()

    def test_03_human_rejection_and_approval_race(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        results = self.concurrent_operations(
            ["human_reject", "automatic"],
            deadline,
        )

        self.assertEqual(
            sum(
                status == "success"
                for status, _ in results
            ),
            1,
        )

        lifecycle = self.lifecycle()

        self.assertIn(
            lifecycle.state,
            {"approved", "rejected"},
        )

        self.assert_review_status(
            lifecycle.state
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assert_sequential_history()

    def test_04_hold_and_automatic_approval_race(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        results = self.concurrent_operations(
            ["hold", "automatic"],
            deadline,
        )

        self.assertEqual(
            results[0][0], "success"
        )

        lifecycle = self.lifecycle()

        self.assertEqual(
            lifecycle.state, "held"
        )

        self.assertTrue(
            lifecycle.human_hold_active
        )

        if results[1][0] == "success":

            self.assert_review_status("approved")

            self.assertEqual(
                self.count(ReviewDecision),
                before + 1,
            )

            self.assertEqual(
                lifecycle.approval_origin,
                "automation",
            )

        else:

            self.assert_review_status(
                "pending_review"
            )

            self.assertEqual(
                self.count(ReviewDecision),
                before,
            )

        self.assert_sequential_history()

    def test_05_concurrent_early_approvals_blocked(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        results = self.concurrent_operations(
            ["automatic"] * 4,
            deadline - timedelta(seconds=1),
        )

        self.assertTrue(
            all(
                status == "blocked"
                for status, _ in results
            )
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assert_sequential_history()

    def test_06_failed_approval_can_be_retried(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_approval_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected approval failure"
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        result = self.automatic_approval(deadline)

        self.assertTrue(result["changed"])

        self.assert_review_status("approved")

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        self.assert_sequential_history()

    def test_07_mandatory_human_review_blocks_approval(self):

        deadline = self.prepare_deadline()

        self.update_configuration(
            human_review_required=True,
            automatic_approval_enabled=False,
        )

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_08_disabled_automatic_approval(self):

        deadline = self.prepare_deadline()

        self.update_configuration(
            automatic_approval_enabled=False,
        )

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_09_replaced_policy_blocks_approval(self):

        deadline = self.prepare_deadline()

        original = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        original.is_active = False

        self.db.flush()

        replacement = AutopilotPolicy(
            workspace_id=self.workspace.id,
            name="Replacement policy",
            version=original.version + 1,
            configuration=dict(
                original.configuration
            ),
            is_active=True,
        )

        self.db.add(replacement)

        self.db.commit()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_10_inconsistent_review_window_blocked(self):

        deadline = self.prepare_deadline()

        lifecycle = self.lifecycle()

        lifecycle.review_deadline_at += (
            timedelta(minutes=1)
        )

        self.db.commit()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                deadline + timedelta(hours=1)
            )

        self.assert_review_status(
            "pending_review"
        )

    def test_11_changed_review_duration_blocked(self):

        deadline = self.prepare_deadline()

        self.update_configuration(
            adaptive_review_enabled=False,
        )

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                deadline + timedelta(hours=4)
            )

        self.assert_review_status(
            "pending_review"
        )

    def test_12_reopened_clip_requires_new_enrollment(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        self.review("reopen")

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                deadline + timedelta(hours=1)
            )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "awaiting_eligibility",
        )

        self.assertIsNone(
            self.lifecycle().approved_at
        )

        self.assertIsNone(
            self.lifecycle().approval_origin
        )

        self.assert_sequential_history()

    def test_13_approval_persists_across_sessions(self):

        deadline = self.prepare_deadline()

        first = self.automatic_approval(deadline)

        self.db.expire_all()

        second = self.automatic_approval(
            deadline + timedelta(hours=1)
        )

        self.assertFalse(second["changed"])

        self.assertEqual(
            first["approved_at"],
            second["approved_at"],
        )

        self.assertEqual(
            first["state_version"],
            second["state_version"],
        )

        self.assert_sequential_history()

    def test_14_active_transaction_rejected(self):

        deadline = self.prepare_deadline()

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            session.begin()

            with self.assertRaises(
                AutopilotApprovalError
            ):

                automatically_approve_clip(
                    session,
                    workspace_id=workspace_id,
                    clip_asset_id=clip_id,
                )

            session.rollback()

        self.assert_review_status(
            "pending_review"
        )

    def test_15_audit_links_to_automation_review(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        event = self.latest_event()

        review = self.db.get(
            ReviewDecision,
            event.event_metadata[
                "review_decision_id"
            ],
        )

        self.assertIsNotNone(review)

        self.assertEqual(
            review.clip_asset_id,
            self.clip.id,
        )

        self.assertEqual(
            review.reviewer_type,
            "automation",
        )

        self.assertEqual(
            review.decision,
            "approved",
        )

        self.assertEqual(
            review.created_at,
            self.lifecycle().approved_at,
        )

        self.assert_sequential_history()

    def test_16_concurrent_approval_never_authorizes_publishing(self):

        deadline = self.prepare_deadline()

        results = self.concurrent_operations(
            ["automatic"] * 4,
            deadline,
        )

        for status, result in results:

            self.assertEqual(status, "success")

            self.assertFalse(
                result["publishing_authorized"]
            )

        self.assertIsNone(
            self.lifecycle().handoff_at
        )


if __name__ == "__main__":
    unittest.main()
