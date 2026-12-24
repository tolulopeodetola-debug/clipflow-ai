import unittest

from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    create_engine,
    event,
    select,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ClipAsset, AutopilotPolicy
from app.models.autopilot_retry import AutopilotRetry

import test_autopilot_discovery_service as fixtures


class TestAutopilotRetryModel(unittest.TestCase):

    base = fixtures.TestAutopilotDiscoveryService

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    count = base.count

    def prepare_retry_table(self):

        self.prepare_eligible_score()

        AutopilotRetry.__table__.create(
            bind=self.db.get_bind(),
            checkfirst=True,
        )

        self.policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        self.now = datetime.now(timezone.utc)

    def make_retry(self, **overrides):

        values = {
            "clip_asset_id": self.clip.id,
            "policy_id": self.policy.id,
            "action": "enroll",
            "last_outcome": "failed",
            "consecutive_failures": 1,
            "last_attempted_at": self.now,
            "next_retry_at": (
                self.now + timedelta(seconds=30)
            ),
            "last_error": "Synthetic processing failure.",
        }

        values.update(overrides)

        return AutopilotRetry(**values)

    def persist(self, **overrides):

        retry = self.make_retry(**overrides)

        self.db.add(retry)

        self.db.commit()

        return retry

    def assert_invalid(self, **overrides):

        self.db.add(
            self.make_retry(**overrides)
        )

        with self.assertRaises(IntegrityError):

            self.db.commit()

        self.db.rollback()

    def test_01_create_retry_record(self):

        self.prepare_retry_table()

        retry = self.persist()

        self.assertIsNotNone(retry.id)

        self.assertEqual(
            retry.consecutive_failures, 1
        )

        self.assertEqual(
            self.count(AutopilotRetry), 1
        )

    def test_02_enrollment_and_approval_are_separate(self):

        self.prepare_retry_table()

        self.persist(action="enroll")

        self.persist(action="automatic_approve")

        self.assertEqual(
            self.count(AutopilotRetry), 2
        )

    def test_03_duplicate_identity_rejected(self):

        self.prepare_retry_table()

        self.persist()

        self.assert_invalid()

        self.assertEqual(
            self.count(AutopilotRetry), 1
        )

    def test_04_invalid_action_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(action="publish")

    def test_05_invalid_outcome_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(last_outcome="approved")

    def test_06_zero_failures_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(consecutive_failures=0)

    def test_07_negative_failures_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(consecutive_failures=-1)

    def test_08_retry_before_attempt_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(
            next_retry_at=(
                self.now - timedelta(seconds=1)
            )
        )

    def test_09_equal_retry_timestamp_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(
            next_retry_at=self.now
        )

    def test_10_oversized_error_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(
            last_error="x" * 1001
        )

    def test_11_unknown_clip_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(
            clip_asset_id=(
                "00000000-0000-0000-0000-000000000000"
            )
        )

    def test_12_unknown_policy_rejected(self):

        self.prepare_retry_table()

        self.assert_invalid(
            policy_id=(
                "00000000-0000-0000-0000-000000000000"
            )
        )

    def test_13_blocked_outcome_supported(self):

        self.prepare_retry_table()

        retry = self.persist(
            last_outcome="blocked",
            next_retry_at=(
                self.now + timedelta(minutes=15)
            ),
        )

        self.assertEqual(
            retry.last_outcome, "blocked"
        )

    def test_14_retry_survives_new_session(self):

        self.prepare_retry_table()

        retry = self.persist()

        retry_id = retry.id

        with Session(
            bind=self.db.get_bind()
        ) as session:

            stored = session.get(
                AutopilotRetry,
                retry_id,
            )

            self.assertIsNotNone(stored)

            self.assertEqual(
                stored.consecutive_failures, 1
            )

    def test_15_retry_can_be_updated(self):

        self.prepare_retry_table()

        retry = self.persist()

        retry.consecutive_failures = 2

        retry.next_retry_at = (
            self.now + timedelta(seconds=60)
        )

        self.db.commit()

        self.db.refresh(retry)

        self.assertEqual(
            retry.consecutive_failures, 2
        )

    def test_16_retry_can_be_cleared(self):

        self.prepare_retry_table()

        retry = self.persist()

        self.db.delete(retry)

        self.db.commit()

        self.assertEqual(
            self.count(AutopilotRetry), 0
        )

    def test_17_retry_rollback(self):

        self.prepare_retry_table()

        self.db.add(self.make_retry())

        self.db.flush()

        self.db.rollback()

        self.assertEqual(
            self.count(AutopilotRetry), 0
        )

    def test_18_retry_does_not_change_review(self):

        self.prepare_retry_table()

        previous = self.clip.review_status

        self.persist()

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            previous,
        )


if __name__ == "__main__":
    unittest.main()
