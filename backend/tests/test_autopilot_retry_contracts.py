import unittest

from datetime import datetime, timedelta, timezone

from app.services.autopilot_retry_contracts import (
    AutopilotRetryError,
    calculate_retry_delay_seconds,
    calculate_retry_schedule,
)


class TestAutopilotRetryContracts(unittest.TestCase):

    def setUp(self):

        self.now = datetime(
            2026, 12, 6, 12, 0,
            tzinfo=timezone.utc,
        )

    def schedule(
        self,
        outcome="failed",
        previous_failures=0,
        attempted_at=None,
    ):

        return calculate_retry_schedule(
            outcome=outcome,
            previous_failures=previous_failures,
            attempted_at=(
                self.now
                if attempted_at is None
                else attempted_at
            ),
        )

    def test_01_first_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(1),
            30,
        )

    def test_02_second_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(2),
            60,
        )

    def test_03_third_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(3),
            300,
        )

    def test_04_fourth_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(4),
            900,
        )

    def test_05_fifth_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(5),
            1800,
        )

    def test_06_sixth_failure_delay(self):

        self.assertEqual(
            calculate_retry_delay_seconds(6),
            3600,
        )

    def test_07_maximum_delay_capped(self):

        for count in (7, 10, 100, 1000000):

            self.assertEqual(
                calculate_retry_delay_seconds(count),
                3600,
            )

    def test_08_invalid_failure_counts(self):

        for count in (
            0, -1, True, 1.5, "1", None
        ):

            with self.subTest(count=count):

                with self.assertRaises(
                    AutopilotRetryError
                ):

                    calculate_retry_delay_seconds(
                        count
                    )

    def test_09_failed_outcome_increments_count(self):

        result = self.schedule(
            previous_failures=2
        )

        self.assertEqual(
            result.consecutive_failures,
            3,
        )

        self.assertEqual(
            result.delay_seconds,
            300,
        )

    def test_10_blocked_outcome_recheck_delay(self):

        result = self.schedule(
            outcome="blocked"
        )

        self.assertEqual(
            result.delay_seconds,
            900,
        )

    def test_11_repeated_blocked_outcome_backoff(self):

        result = self.schedule(
            outcome="blocked",
            previous_failures=5,
        )

        self.assertEqual(
            result.delay_seconds,
            3600,
        )

    def test_12_enrollment_resets_failures(self):

        result = self.schedule(
            outcome="enrolled",
            previous_failures=5,
        )

        self.assertEqual(
            result.consecutive_failures,
            0,
        )

        self.assertIsNone(result.retry_at)

        self.assertIsNone(result.delay_seconds)

    def test_13_approval_resets_failures(self):

        result = self.schedule(
            outcome="approved",
            previous_failures=5,
        )

        self.assertEqual(
            result.consecutive_failures,
            0,
        )

        self.assertIsNone(result.retry_at)

    def test_14_unchanged_resets_failures(self):

        result = self.schedule(
            outcome="unchanged",
            previous_failures=5,
        )

        self.assertEqual(
            result.consecutive_failures,
            0,
        )

        self.assertIsNone(result.retry_at)

    def test_15_exact_retry_timestamp(self):

        result = self.schedule()

        self.assertEqual(
            result.retry_at,
            self.now + timedelta(seconds=30),
        )

    def test_16_retry_not_due_early(self):

        result = self.schedule()

        self.assertFalse(
            result.is_due(
                self.now + timedelta(seconds=29)
            )
        )

    def test_17_retry_due_at_boundary(self):

        result = self.schedule()

        self.assertTrue(
            result.is_due(result.retry_at)
        )

    def test_18_overdue_retry(self):

        result = self.schedule()

        self.assertTrue(
            result.is_due(
                result.retry_at
                + timedelta(hours=1)
            )
        )

    def test_19_success_has_no_retry(self):

        result = self.schedule(
            outcome="approved"
        )

        self.assertFalse(
            result.is_due(
                self.now + timedelta(days=1)
            )
        )

    def test_20_timezone_normalization(self):

        local_time = self.now.astimezone(
            timezone(timedelta(hours=-7))
        )

        result = self.schedule(
            attempted_at=local_time
        )

        self.assertEqual(
            result.attempted_at.tzinfo,
            timezone.utc,
        )

        self.assertEqual(
            result.attempted_at,
            self.now,
        )

    def test_21_naive_timestamp_rejected(self):

        with self.assertRaises(
            AutopilotRetryError
        ):

            self.schedule(
                attempted_at=self.now.replace(
                    tzinfo=None
                )
            )

    def test_22_invalid_outcomes_rejected(self):

        for outcome in (
            "planned",
            "published",
            "held",
            "rejected",
            "",
            None,
            [],
        ):

            with self.subTest(outcome=outcome):

                with self.assertRaises(
                    AutopilotRetryError
                ):

                    self.schedule(
                        outcome=outcome
                    )

    def test_23_invalid_previous_failures(self):

        for count in (
            -1, True, 1.5, "0", None
        ):

            with self.subTest(count=count):

                with self.assertRaises(
                    AutopilotRetryError
                ):

                    self.schedule(
                        previous_failures=count
                    )

    def test_24_serialization_and_authorization(self):

        result = self.schedule().to_dict()

        self.assertEqual(
            result["schema_version"],
            "1.0",
        )

        self.assertEqual(
            result["delay_seconds"],
            30,
        )

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assertEqual(
            result["retry_at"],
            (
                self.now + timedelta(seconds=30)
            ).isoformat(),
        )

    def test_25_timestamp_overflow_rejected(self):

        with self.assertRaises(
            AutopilotRetryError
        ):

            self.schedule(
                attempted_at=datetime.max.replace(
                    tzinfo=timezone.utc
                )
            )

    def test_26_invalid_due_timestamp_rejected(self):

        result = self.schedule()

        with self.assertRaises(
            AutopilotRetryError
        ):

            result.is_due(
                self.now.replace(tzinfo=None)
            )


if __name__ == "__main__":
    unittest.main()
