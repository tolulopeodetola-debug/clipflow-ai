import unittest

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AutopilotRetry,
    ClipAutopilot,
    ReviewDecision,
)

from app.services.autopilot_discovery_service import (
    AutopilotWorkItem,
    discover_autopilot_work,
)

from app.services.autopilot_cycle_service import (
    run_autopilot_cycle,
)

import test_autopilot_retry_service as fixtures


class TestAutopilotCycleRetry(unittest.TestCase):

    base = fixtures.TestAutopilotRetryService

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    prepare_retry_table = base.prepare_retry_table
    count = base.count
    record = base.record

    def prepare(self):

        self.prepare_retry_table()

        self.item = AutopilotWorkItem(
            workspace_id=self.workspace.id,
            clip_asset_id=self.clip.id,
            policy_id=self.policy.id,
            lifecycle_id=None,
            action="enroll",
        )

        self.db.commit()

    def cycle(self, dry_run=False, items=None):

        bind = self.db.get_bind()

        self.db.commit()

        with patch(
            "app.services.autopilot_cycle_service."
            "discover_autopilot_work",
            return_value=(
                [self.item]
                if items is None
                else items
            ),
        ):

            return run_autopilot_cycle(
                limit=50,
                dry_run=dry_run,
                session_factory=lambda: Session(
                    bind=bind
                ),
            )

    def retry(self, action="enroll"):

        self.db.expire_all()

        return self.db.scalar(
            select(AutopilotRetry).where(
                AutopilotRetry.clip_asset_id
                == self.item.clip_asset_id,
                AutopilotRetry.policy_id
                == self.item.policy_id,
                AutopilotRetry.action == action,
            )
        )

    def fail_cycle(self):

        with patch(
            "app.services.autopilot_cycle_service."
            "enroll_clip_for_review",
            side_effect=RuntimeError(
                "Synthetic processing failure."
            ),
        ):

            return self.cycle()

    def test_01_successful_enrollment(self):

        self.prepare()

        result = self.cycle()

        self.assertEqual(result["enrolled"], 1)

        self.assertTrue(
            result["outcomes"][0]["retry_persisted"]
        )

        self.assertIsNone(self.retry())

    def test_02_unexpected_failure_persists_retry(self):

        self.prepare()

        result = self.fail_cycle()

        self.assertEqual(result["failed"], 1)

        retry = self.retry()

        self.assertIsNotNone(retry)

        self.assertEqual(
            retry.consecutive_failures,
            1,
        )

        self.assertEqual(
            retry.last_outcome,
            "failed",
        )

    def test_03_failure_reports_retry_deadline(self):

        self.prepare()

        result = self.fail_cycle()

        outcome = result["outcomes"][0]

        self.assertTrue(
            outcome["retry_persisted"]
        )

        self.assertIsNotNone(
            outcome["next_retry_at"]
        )

    def test_04_blocked_operation_persists_retry(self):

        self.prepare()

        from app.services.autopilot_deadline_service import (
            AutopilotDeadlineError,
        )

        with patch(
            "app.services.autopilot_cycle_service."
            "enroll_clip_for_review",
            side_effect=AutopilotDeadlineError(
                "Synthetic eligibility blocker."
            ),
        ):

            result = self.cycle()

        self.assertEqual(result["blocked"], 1)

        retry = self.retry()

        self.assertEqual(
            retry.last_outcome,
            "blocked",
        )

        self.assertEqual(
            retry.next_retry_at
            - retry.last_attempted_at,
            timedelta(minutes=15),
        )

    def test_05_success_clears_previous_failure(self):

        self.prepare()

        self.record(
            attempted_at=(
                datetime.now(timezone.utc)
                - timedelta(minutes=5)
            )
        )

        result = self.cycle()

        self.assertEqual(result["enrolled"], 1)

        self.assertIsNone(self.retry())

    def test_06_dry_run_does_not_create_retry(self):

        self.prepare()

        result = self.cycle(dry_run=True)

        self.assertEqual(result["planned"], 1)

        self.assertIsNone(self.retry())

        self.assertIsNone(
            result["outcomes"][0]["retry_persisted"]
        )

    def test_07_dry_run_does_not_clear_retry(self):

        self.prepare()

        self.record()

        self.cycle(dry_run=True)

        self.assertIsNotNone(self.retry())

    def test_08_failure_does_not_create_review(self):

        self.prepare()

        before = self.count(ReviewDecision)

        self.fail_cycle()

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

    def test_09_retry_persistence_failure_reported(self):

        self.prepare()

        with patch(
            "app.services.autopilot_cycle_service."
            "record_retry_outcome",
            side_effect=RuntimeError(
                "Synthetic persistence failure."
            ),
        ):

            result = self.fail_cycle()

        self.assertEqual(result["failed"], 1)

        self.assertEqual(
            result["retry_persistence_failures"],
            1,
        )

        self.assertFalse(
            result["outcomes"][0]["retry_persisted"]
        )

        self.assertIsNone(self.retry())

    def test_10_committed_success_not_reported_as_failed(self):

        self.prepare()

        with patch(
            "app.services.autopilot_cycle_service."
            "record_retry_outcome",
            side_effect=RuntimeError(
                "Synthetic persistence failure."
            ),
        ):

            result = self.cycle()

        self.assertEqual(result["enrolled"], 1)

        self.assertEqual(result["failed"], 0)

        self.assertEqual(
            result["retry_persistence_failures"],
            1,
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            1,
        )

    def test_11_failed_clip_excluded_from_next_discovery(self):

        self.prepare()

        self.fail_cycle()

        self.db.expire_all()

        items = discover_autopilot_work(
            self.db,
            limit=50,
        )

        self.assertNotIn(
            self.item.clip_asset_id,
            [
                item.clip_asset_id
                for item in items
                if item.action == "enroll"
            ],
        )

    def test_12_retry_becomes_discoverable_at_deadline(self):

        self.prepare()

        self.fail_cycle()

        retry = self.retry()

        deadline = retry.next_retry_at

        if deadline.tzinfo is None:

            deadline = deadline.replace(
                tzinfo=timezone.utc
            )

        with patch(
            "app.services.autopilot_discovery_service.utc_now",
            return_value=deadline,
        ):

            items = discover_autopilot_work(
                self.db,
                limit=50,
            )

        self.assertIn(
            self.item.clip_asset_id,
            [
                item.clip_asset_id
                for item in items
                if item.action == "enroll"
            ],
        )

    def test_13_empty_cycle_has_no_retry_errors(self):

        self.prepare()

        result = self.cycle(items=[])

        self.assertEqual(result["processed"], 0)

        self.assertEqual(
            result["retry_persistence_failures"],
            0,
        )

    def test_14_publishing_remains_unauthorized(self):

        self.prepare()

        result = self.fail_cycle()

        self.assertFalse(
            result["publishing_authorized"]
        )


if __name__ == "__main__":
    unittest.main()
