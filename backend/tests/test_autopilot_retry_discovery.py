import unittest

from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import select

from app.models import (
    AutopilotRetry,
    AutopilotPolicy,
    ClipAutopilot,
    ClipAsset,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_discovery_service import (
    discover_autopilot_work,
)

import test_autopilot_retry_service as fixtures


class TestAutopilotRetryDiscovery(unittest.TestCase):

    base = fixtures.TestAutopilotRetryService

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    prepare_retry_table = base.prepare_retry_table
    count = base.count
    record = base.record

    def discover(self, now=None, limit=50):

        self.db.expire_all()

        with patch(
            "app.services.autopilot_discovery_service.utc_now",
            return_value=(
                self.now if now is None else now
            ),
        ):

            return discover_autopilot_work(
                self.db,
                limit=limit,
            )

    def selected(self, now=None, limit=50):

        clip_id = self.clip.id

        return [
            item
            for item in self.discover(
                now=now,
                limit=limit,
            )
            if item.clip_asset_id == clip_id
        ]

    def set_retries_enabled(self, enabled):

        policy = self.db.get(
            AutopilotPolicy,
            self.policy.id,
        )

        configuration = dict(
            policy.configuration
        )

        configuration[
            "automatic_retries_enabled"
        ] = enabled

        policy.configuration = configuration

        self.db.commit()

    def test_01_clip_without_retry_is_discovered(self):

        self.prepare_retry_table()

        self.assertEqual(
            len(self.selected()),
            1,
        )

    def test_02_future_retry_excluded(self):

        self.prepare_retry_table()

        self.record()

        self.assertEqual(
            self.selected(),
            [],
        )

    def test_03_retry_before_deadline_excluded(self):

        self.prepare_retry_table()

        self.record()

        self.assertEqual(
            self.selected(
                now=self.now + timedelta(seconds=29)
            ),
            [],
        )

    def test_04_exact_retry_deadline_included(self):

        self.prepare_retry_table()

        self.record()

        self.assertEqual(
            len(
                self.selected(
                    now=self.now + timedelta(seconds=30)
                )
            ),
            1,
        )

    def test_05_overdue_retry_included(self):

        self.prepare_retry_table()

        self.record()

        self.assertEqual(
            len(
                self.selected(
                    now=self.now + timedelta(minutes=5)
                )
            ),
            1,
        )

    def test_06_blocked_retry_excluded(self):

        self.prepare_retry_table()

        self.record(
            outcome="blocked"
        )

        self.assertEqual(
            self.selected(
                now=self.now + timedelta(minutes=14)
            ),
            [],
        )

    def test_07_blocked_retry_due_included(self):

        self.prepare_retry_table()

        self.record(
            outcome="blocked"
        )

        self.assertEqual(
            len(
                self.selected(
                    now=self.now + timedelta(minutes=15)
                )
            ),
            1,
        )

    def test_08_other_action_retry_does_not_block(self):

        self.prepare_retry_table()

        self.record(
            action="automatic_approve"
        )

        items = self.selected()

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "enroll",
        )

    def test_09_disabled_retries_allow_first_attempt(self):

        self.prepare_retry_table()

        self.set_retries_enabled(False)

        self.assertEqual(
            len(self.selected()),
            1,
        )

    def test_10_disabled_retries_exclude_previous_failure(self):

        self.prepare_retry_table()

        self.record()

        self.set_retries_enabled(False)

        self.assertEqual(
            self.selected(
                now=self.now + timedelta(days=1)
            ),
            [],
        )

    def test_11_reenabled_retries_restore_due_candidate(self):

        self.prepare_retry_table()

        self.record()

        self.set_retries_enabled(False)

        self.set_retries_enabled(True)

        self.assertEqual(
            len(
                self.selected(
                    now=self.now + timedelta(seconds=30)
                )
            ),
            1,
        )

    def test_12_successful_outcome_clears_restriction(self):

        self.prepare_retry_table()

        self.record()

        self.record(
            outcome="enrolled",
            attempted_at=(
                self.now + timedelta(seconds=1)
            ),
        )

        self.assertEqual(
            len(
                self.selected(
                    now=self.now + timedelta(seconds=1)
                )
            ),
            1,
        )

    def test_13_rejected_clip_remains_excluded(self):

        self.prepare_retry_table()

        self.record()

        self.clip.review_status = "rejected"

        self.db.commit()

        self.assertEqual(
            self.selected(
                now=self.now + timedelta(days=1)
            ),
            [],
        )

    def test_14_discovery_does_not_clear_due_retry(self):

        self.prepare_retry_table()

        self.record()

        self.selected(
            now=self.now + timedelta(minutes=5)
        )

        self.assertEqual(
            self.count(AutopilotRetry),
            1,
        )

    def test_15_discovery_is_read_only(self):

        self.prepare_retry_table()

        self.record()

        models = [
            AutopilotRetry,
            AutopilotPolicy,
            ClipAutopilot,
            ClipAsset,
            AutopilotEvent,
            ReviewDecision,
        ]

        before = {
            model.__tablename__: self.count(model)
            for model in models
        }

        self.discover()

        after = {
            model.__tablename__: self.count(model)
            for model in models
        }

        self.assertEqual(before, after)

    def test_16_deferred_clip_does_not_consume_batch_slot(self):

        self.prepare_retry_table()

        clip_id = self.clip.id

        self.clip.created_at = (
            self.now - timedelta(days=3650)
        )

        self.db.commit()

        first = self.discover(limit=1)

        self.assertEqual(len(first), 1)

        self.assertEqual(
            first[0].clip_asset_id,
            clip_id,
        )

        self.record()

        remaining = self.discover(limit=50)

        self.assertTrue(
            remaining,
            "Fixture requires another discoverable clip."
        )

        next_batch = self.discover(limit=1)

        self.assertEqual(len(next_batch), 1)

        self.assertNotEqual(
            next_batch[0].clip_asset_id,
            clip_id,
        )

        self.assertEqual(
            next_batch[0],
            remaining[0],
        )

    def test_17_retry_failure_count_unchanged_by_discovery(self):

        self.prepare_retry_table()

        self.record()

        self.discover()

        self.discover(
            now=self.now + timedelta(hours=1)
        )

        self.db.expire_all()

        retry = self.db.scalar(
            select(AutopilotRetry)
        )

        self.assertEqual(
            retry.consecutive_failures,
            1,
        )


if __name__ == "__main__":
    unittest.main()
