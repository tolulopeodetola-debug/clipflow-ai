import unittest

from datetime import timedelta
from unittest.mock import patch

from sqlalchemy.orm import Session

from app.models import (
    AutopilotRetry,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_retry_service import (
    AutopilotRetryPersistenceError,
    record_retry_outcome,
)

import test_autopilot_retry_model as fixtures


class TestAutopilotRetryService(unittest.TestCase):

    base = fixtures.TestAutopilotRetryModel

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    prepare_retry_table = base.prepare_retry_table
    count = base.count

    def record(
        self,
        outcome="failed",
        action="enroll",
        attempted_at=None,
        reason="Synthetic retry failure.",
        **overrides,
    ):

        bind = self.db.get_bind()

        values = {
            "workspace_id": self.workspace.id,
            "clip_asset_id": self.clip.id,
            "policy_id": self.policy.id,
            "action": action,
            "outcome": outcome,
            "attempted_at": (
                self.now
                if attempted_at is None
                else attempted_at
            ),
            "reason": reason,
        }

        values.update(overrides)

        self.db.commit()

        with Session(bind=bind) as session:

            return record_retry_outcome(
                session,
                **values,
            )

    def test_01_first_failure_persisted(self):

        self.prepare_retry_table()

        result = self.record()

        self.assertTrue(result["changed"])

        self.assertEqual(
            result["retry"]["consecutive_failures"],
            1,
        )

        self.assertEqual(
            self.count(AutopilotRetry),
            1,
        )

    def test_02_second_failure_updates_record(self):

        self.prepare_retry_table()

        first = self.record()

        second = self.record(
            attempted_at=self.now + timedelta(seconds=30)
        )

        self.assertEqual(
            first["retry"]["retry_id"],
            second["retry"]["retry_id"],
        )

        self.assertEqual(
            second["retry"]["consecutive_failures"],
            2,
        )

        self.assertEqual(
            self.count(AutopilotRetry),
            1,
        )

    def test_03_blocked_retry_delay(self):

        self.prepare_retry_table()

        result = self.record(outcome="blocked")

        self.assertEqual(
            result["retry"]["next_retry_at"],
            (
                self.now + timedelta(minutes=15)
            ).isoformat(),
        )

    def test_04_success_clears_retry(self):

        self.prepare_retry_table()

        self.record()

        result = self.record(
            outcome="enrolled",
            attempted_at=self.now + timedelta(seconds=30),
        )

        self.assertTrue(result["cleared"])

        self.assertIsNone(result["retry"])

        self.assertEqual(
            self.count(AutopilotRetry),
            0,
        )

    def test_05_success_without_retry_is_idempotent(self):

        self.prepare_retry_table()

        result = self.record(
            outcome="enrolled"
        )

        self.assertFalse(result["changed"])

        self.assertEqual(
            self.count(AutopilotRetry),
            0,
        )

    def test_06_unchanged_clears_retry(self):

        self.prepare_retry_table()

        self.record()

        result = self.record(
            outcome="unchanged",
            attempted_at=self.now + timedelta(seconds=30),
        )

        self.assertTrue(result["cleared"])

    def test_07_actions_are_independent(self):

        self.prepare_retry_table()

        self.record(action="enroll")

        self.record(
            action="automatic_approve"
        )

        self.assertEqual(
            self.count(AutopilotRetry),
            2,
        )

        self.record(
            action="automatic_approve",
            outcome="approved",
            attempted_at=self.now + timedelta(seconds=30),
        )

        self.assertEqual(
            self.count(AutopilotRetry),
            1,
        )

    def test_08_duplicate_attempt_ignored(self):

        self.prepare_retry_table()

        self.record()

        result = self.record()

        self.assertTrue(result["stale"])

        self.assertFalse(result["changed"])

        self.assertEqual(
            result["retry"]["consecutive_failures"],
            1,
        )

    def test_09_older_failure_ignored(self):

        self.prepare_retry_table()

        self.record()

        result = self.record(
            attempted_at=self.now - timedelta(seconds=1)
        )

        self.assertTrue(result["stale"])

    def test_10_older_success_cannot_clear_newer_retry(self):

        self.prepare_retry_table()

        self.record()

        result = self.record(
            outcome="enrolled",
            attempted_at=self.now - timedelta(seconds=1),
        )

        self.assertTrue(result["stale"])

        self.assertFalse(result["cleared"])

        self.assertEqual(
            self.count(AutopilotRetry),
            1,
        )

    def test_11_invalid_workspace_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(
                workspace_id=(
                    "00000000-0000-0000-0000-000000000000"
                )
            )

        self.assertEqual(
            self.count(AutopilotRetry),
            0,
        )

    def test_12_unknown_clip_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(
                clip_asset_id=(
                    "00000000-0000-0000-0000-000000000000"
                )
            )

    def test_13_unknown_policy_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(
                policy_id=(
                    "00000000-0000-0000-0000-000000000000"
                )
            )

    def test_14_invalid_action_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(action="publish")

    def test_15_invalid_outcome_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(outcome="published")

    def test_16_mismatched_action_outcome_rejected(self):

        self.prepare_retry_table()

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            self.record(
                action="enroll",
                outcome="approved",
            )

    def test_17_error_length_bounded(self):

        self.prepare_retry_table()

        result = self.record(
            reason="x" * 2000
        )

        self.assertEqual(
            len(result["retry"]["last_error"]),
            1000,
        )

    def test_18_persistence_failure_rolls_back(self):

        self.prepare_retry_table()

        with patch(
            "app.services.autopilot_retry_service.serialize_retry",
            side_effect=RuntimeError("Injected failure"),
        ):

            with self.assertRaises(RuntimeError):

                self.record()

        self.assertEqual(
            self.count(AutopilotRetry),
            0,
        )

    def test_19_failed_update_preserves_existing_retry(self):

        self.prepare_retry_table()

        first = self.record()

        with patch(
            "app.services.autopilot_retry_service.serialize_retry",
            side_effect=RuntimeError("Injected failure"),
        ):

            with self.assertRaises(RuntimeError):

                self.record(
                    attempted_at=(
                        self.now + timedelta(seconds=30)
                    )
                )

        self.db.expire_all()

        retry = self.db.get(
            AutopilotRetry,
            first["retry"]["retry_id"],
        )

        self.assertEqual(
            retry.consecutive_failures,
            1,
        )

    def test_20_retry_does_not_modify_review_or_lifecycle(self):

        self.prepare_retry_table()

        previous_status = self.clip.review_status

        previous_reviews = self.count(
            ReviewDecision
        )

        self.record()

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            previous_status,
        )

        self.assertEqual(
            self.count(ReviewDecision),
            previous_reviews,
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            0,
        )

    def test_21_no_approval_or_publishing_authorization(self):

        self.prepare_retry_table()

        result = self.record()

        self.assertFalse(
            result["retry"][
                "automatic_approval_authorized"
            ]
        )

        self.assertFalse(
            result["retry"][
                "publishing_authorized"
            ]
        )

    def test_22_active_transaction_rejected(self):

        self.prepare_retry_table()

        values = {
            "workspace_id": self.workspace.id,
            "clip_asset_id": self.clip.id,
            "policy_id": self.policy.id,
            "action": "enroll",
            "outcome": "failed",
            "attempted_at": self.now,
        }

        with self.assertRaises(
            AutopilotRetryPersistenceError
        ):

            record_retry_outcome(
                self.db,
                **values,
            )


if __name__ == "__main__":
    unittest.main()
