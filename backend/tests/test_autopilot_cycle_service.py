import unittest

from datetime import timedelta
from unittest.mock import patch

from sqlalchemy.orm import Session

import test_autopilot_discovery_service as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_cycle_service import (
    AutopilotCycleError,
    run_autopilot_cycle,
)

from app.services.autopilot_discovery_service import (
    AutopilotWorkItem,
)


class TestAutopilotCycleService(unittest.TestCase):

    base = fixtures.TestAutopilotDiscoveryService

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
    update_configuration = base.update_configuration

    def cycle(self, *, dry_run=False, limit=50, now=None):

        bind = self.db.get_bind()

        self.db.commit()

        def factory():

            return Session(bind=bind)

        if now is None:

            return run_autopilot_cycle(
                limit=limit,
                dry_run=dry_run,
                session_factory=factory,
            )

        with patch(
            "app.services.autopilot_discovery_service.utc_now",
            return_value=now,
        ), patch(
            "app.services.autopilot_approval_service.utc_now",
            return_value=now,
        ):

            return run_autopilot_cycle(
                limit=limit,
                dry_run=dry_run,
                session_factory=factory,
            )

    def selected_outcome(self, result):

        return next(
            (
                item
                for item in result["outcomes"]
                if item["clip_asset_id"] == self.clip.id
            ),
            None,
        )

    def test_01_empty_cycle(self):

        result = self.cycle()

        self.assertEqual(result["discovered"], 0)

        self.assertEqual(result["processed"], 0)

        self.assertEqual(result["outcomes"], [])

    def test_02_dry_run_preserves_database(self):

        self.prepare_eligible_score()

        before = self.count(ReviewDecision)

        result = self.cycle(dry_run=True)

        self.assertGreater(result["planned"], 0)

        self.assertEqual(result["processed"], 0)

        self.assertEqual(self.count(ClipAutopilot), 0)

        self.assertEqual(self.count(AutopilotEvent), 0)

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_03_cycle_enrolls_eligible_clip(self):

        self.prepare_eligible_score()

        result = self.cycle()

        outcome = self.selected_outcome(result)

        self.assertEqual(outcome["status"], "enrolled")

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assert_review_status("pending_review")

    def test_04_cycle_approves_due_clip(self):

        deadline = self.prepare_deadline()

        result = self.cycle(now=deadline)

        outcome = self.selected_outcome(result)

        self.assertEqual(outcome["status"], "approved")

        self.assert_review_status("approved")

        self.assertEqual(
            self.lifecycle().approval_origin,
            "automation",
        )

    def test_05_cycle_does_not_approve_early(self):

        deadline = self.prepare_deadline()

        result = self.cycle(
            now=deadline - timedelta(seconds=1)
        )

        self.assertIsNone(
            self.selected_outcome(result)
        )

        self.assert_review_status("pending_review")

    def test_06_cycle_respects_hold(self):

        deadline = self.prepare_deadline()

        self.hold_operation()

        result = self.cycle(now=deadline)

        self.assertIsNone(
            self.selected_outcome(result)
        )

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

    def test_07_cycle_respects_rejection(self):

        deadline = self.prepare_deadline()

        self.review("reject")

        result = self.cycle(now=deadline)

        self.assertIsNone(
            self.selected_outcome(result)
        )

        self.assert_review_status("rejected")

    def test_08_cycle_blocks_ineligible_clip(self):

        self.prepare_eligible_score(value=50)

        result = self.cycle()

        outcome = self.selected_outcome(result)

        self.assertEqual(outcome["status"], "blocked")

        self.assertEqual(self.count(ClipAutopilot), 0)

    def test_09_cycle_revalidates_due_score(self):

        deadline = self.prepare_deadline()

        self.score.overall_score = 99

        self.db.commit()

        result = self.cycle(now=deadline)

        outcome = self.selected_outcome(result)

        self.assertEqual(outcome["status"], "blocked")

        self.assert_review_status("pending_review")

    def test_10_repeated_cycles_preserve_deadline(self):

        self.prepare_eligible_score()

        self.cycle()

        original = self.lifecycle().review_deadline_at

        self.cycle()

        self.cycle()

        self.assertEqual(
            self.lifecycle().review_deadline_at,
            original,
        )

        self.assertEqual(self.count(AutopilotEvent), 1)

    def test_11_repeated_cycles_do_not_duplicate_approval(self):

        deadline = self.prepare_deadline()

        self.cycle(now=deadline)

        reviews = self.count(ReviewDecision)

        events = self.count(AutopilotEvent)

        self.cycle(
            now=deadline + timedelta(minutes=1)
        )

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events,
        )

    def test_12_unexpected_failure_is_isolated(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_approval_service.AutopilotEvent",
            side_effect=RuntimeError("Injected failure"),
        ), self.assertLogs(
            "app.services.autopilot_cycle_service",
            level="ERROR",
        ):

            result = self.cycle(now=deadline)

        outcome = self.selected_outcome(result)

        self.assertEqual(outcome["status"], "failed")

        self.assert_review_status("pending_review")

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        recovered = self.cycle(now=deadline)

        self.assertEqual(
            self.selected_outcome(recovered)["status"],
            "approved",
        )

    def test_13_disabled_policy_produces_no_work(self):

        self.prepare_eligible_score()

        self.update_configuration(enabled=False)

        result = self.cycle()

        self.assertEqual(result["discovered"], 0)

    def test_14_cycle_limit_enforced(self):

        self.prepare_eligible_score()

        result = self.cycle(limit=1, dry_run=True)

        self.assertLessEqual(result["discovered"], 1)

    def test_15_invalid_arguments_rejected(self):

        for limit in (0, -1, True, 1001, "50"):

            with self.subTest(limit=limit):

                with self.assertRaises(
                    AutopilotCycleError
                ):

                    self.cycle(limit=limit)

        with self.assertRaises(AutopilotCycleError):

            self.cycle(dry_run="yes")

    def test_16_cycle_counts_are_consistent(self):

        self.prepare_eligible_score()

        result = self.cycle()

        total = sum(
            result[status]
            for status in (
                "planned",
                "enrolled",
                "approved",
                "unchanged",
                "blocked",
                "failed",
            )
        )

        self.assertEqual(total, result["discovered"])

        self.assertEqual(
            len(result["outcomes"]),
            result["discovered"],
        )

    def test_17_dry_run_does_not_dispatch_services(self):

        self.prepare_eligible_score()

        with patch(
            "app.services.autopilot_cycle_service.enroll_clip_for_review"
        ) as enroll, patch(
            "app.services.autopilot_cycle_service.automatically_approve_clip"
        ) as approve:

            self.cycle(dry_run=True)

        enroll.assert_not_called()

        approve.assert_not_called()

    def test_18_no_publishing_authorization(self):

        deadline = self.prepare_deadline()

        result = self.cycle(now=deadline)

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assertIsNone(
            self.lifecycle().handoff_at
        )

    def test_19_failure_does_not_stop_remaining_items(self):

        self.prepare_eligible_score()

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        policy = self.db.scalars(
            __import__("sqlalchemy").select(
                __import__(
                    "app.models",
                    fromlist=["AutopilotPolicy"],
                ).AutopilotPolicy
            )
        ).one()

        items = [
            AutopilotWorkItem(
                workspace_id=workspace_id,
                clip_asset_id=clip_id,
                policy_id=policy.id,
                lifecycle_id=None,
                action="enroll",
            ),
            AutopilotWorkItem(
                workspace_id=workspace_id,
                clip_asset_id=clip_id,
                policy_id=policy.id,
                lifecycle_id=None,
                action="enroll",
            ),
        ]

        with patch(
            "app.services.autopilot_cycle_service.discover_autopilot_work",
            return_value=items,
        ), patch(
            "app.services.autopilot_cycle_service.enroll_clip_for_review",
            side_effect=[
                RuntimeError("Injected failure"),
                {
                    "created": True,
                    "lifecycle_id": "synthetic-lifecycle",
                },
            ],
        ) as dispatch, self.assertLogs(
            "app.services.autopilot_cycle_service",
            level="ERROR",
        ):

            result = self.cycle()

        self.assertEqual(dispatch.call_count, 2)

        self.assertEqual(result["failed"], 1)

        self.assertEqual(result["enrolled"], 1)

    def test_20_default_mode_is_dry_run(self):

        self.prepare_eligible_score()

        bind = self.db.get_bind()

        self.db.commit()

        result = run_autopilot_cycle(
            session_factory=lambda: Session(bind=bind)
        )

        self.assertTrue(result["dry_run"])

        self.assertEqual(result["processed"], 0)

        self.assertEqual(self.count(ClipAutopilot), 0)


if __name__ == "__main__":
    unittest.main()
