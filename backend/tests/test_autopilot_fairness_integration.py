import unittest

from unittest.mock import MagicMock, patch

from app.services.autopilot_cycle_service import (
    run_autopilot_cycle,
    AutopilotCycleError,
)

from app.services.autopilot_fairness import (
    allocate_autopilot_batch,
)


class TestAutopilotFairnessIntegration(
    unittest.TestCase
):

    def run_cycle(self, **kwargs):

        factory = MagicMock()

        session = (
            factory.return_value
            .__enter__.return_value
        )

        with patch(
            "app.services.autopilot_cycle_service."
            "discover_autopilot_work",
            return_value=[],
        ) as discover:

            result = run_autopilot_cycle(
                session_factory=factory,
                **kwargs,
            )

        return result, discover, session

    def test_01_default_discovery_compatibility(self):

        result, discover, session = self.run_cycle()

        discover.assert_called_once_with(
            session,
            limit=50,
        )

        self.assertEqual(result["discovered"], 0)

    def test_02_enrollment_preference_forwarded(self):

        result, discover, session = self.run_cycle(
            limit=1,
            prefer_enrollment=True,
        )

        discover.assert_called_once_with(
            session,
            limit=1,
            prefer_enrollment=True,
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_03_approval_preference_forwarded(self):

        _, discover, session = self.run_cycle(
            limit=1,
            prefer_enrollment=False,
        )

        discover.assert_called_once_with(
            session,
            limit=1,
        )

    def test_04_invalid_preference_rejected(self):

        for value in (
            None, 1, "true", [],
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotCycleError
                ):

                    self.run_cycle(
                        prefer_enrollment=value
                    )

    def test_05_dry_run_remains_default(self):

        result, _, _ = self.run_cycle(
            limit=1,
            prefer_enrollment=True,
        )

        self.assertTrue(result["dry_run"])

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_06_alternating_allocation(self):

        actions = []

        for cycle_number in range(1, 11):

            result = allocate_autopilot_batch(
                limit=1,
                available_approvals=100,
                available_enrollments=100,
                prefer_enrollment=(
                    cycle_number % 2 == 0
                ),
            )

            actions.append(
                "enroll"
                if result.enrollments
                else "automatic_approve"
            )

        self.assertEqual(
            actions,
            [
                "automatic_approve",
                "enroll",
            ] * 5,
        )

    def test_07_empty_preferred_queue(self):

        result = allocate_autopilot_batch(
            limit=1,
            available_approvals=100,
            available_enrollments=0,
            prefer_enrollment=True,
        )

        self.assertEqual(result.approvals, 1)
        self.assertEqual(result.enrollments, 0)

    def test_08_default_batch_unaffected(self):

        for preference in (True, False):

            result = allocate_autopilot_batch(
                limit=50,
                available_approvals=100,
                available_enrollments=100,
                prefer_enrollment=preference,
            )

            self.assertEqual(result.approvals, 40)
            self.assertEqual(result.enrollments, 10)

    def test_09_empty_cycle_no_processing(self):

        result, _, _ = self.run_cycle(
            limit=1,
            prefer_enrollment=True,
        )

        self.assertEqual(result["processed"], 0)

        self.assertEqual(
            result["retry_persistence_failures"],
            0,
        )


if __name__ == "__main__":

    unittest.main()
