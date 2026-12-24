import unittest

from app.services.autopilot_fairness import (
    allocate_autopilot_batch,
)


class TestAutopilotFairness(unittest.TestCase):

    def allocate(self, limit, approvals, enrollments, **kwargs):

        return allocate_autopilot_batch(
            limit=limit,
            available_approvals=approvals,
            available_enrollments=enrollments,
            **kwargs,
        )

    def assert_allocation(self, result, approvals, enrollments):

        self.assertEqual(result.approvals, approvals)
        self.assertEqual(result.enrollments, enrollments)
        self.assertEqual(
            result.total,
            approvals + enrollments,
        )

    def test_01_default_batch(self):

        self.assert_allocation(
            self.allocate(50, 100, 100),
            40, 10,
        )

    def test_02_approvals_only(self):

        self.assert_allocation(
            self.allocate(50, 100, 0),
            50, 0,
        )

    def test_03_enrollments_only(self):

        self.assert_allocation(
            self.allocate(50, 0, 100),
            0, 50,
        )

    def test_04_empty_queues(self):

        self.assert_allocation(
            self.allocate(50, 0, 0),
            0, 0,
        )

    def test_05_unused_approval_capacity(self):

        self.assert_allocation(
            self.allocate(50, 5, 100),
            5, 45,
        )

    def test_06_unused_enrollment_capacity(self):

        self.assert_allocation(
            self.allocate(50, 100, 3),
            47, 3,
        )

    def test_07_both_queues_below_capacity(self):

        self.assert_allocation(
            self.allocate(50, 5, 3),
            5, 3,
        )

    def test_08_minimum_enrollment_reserve(self):

        self.assert_allocation(
            self.allocate(2, 100, 100),
            1, 1,
        )

    def test_09_small_batch(self):

        self.assert_allocation(
            self.allocate(5, 100, 100),
            4, 1,
        )

    def test_10_single_item_approval_priority(self):

        self.assert_allocation(
            self.allocate(1, 10, 10),
            1, 0,
        )

    def test_11_single_item_enrollment_priority(self):

        self.assert_allocation(
            self.allocate(
                1, 10, 10,
                prefer_enrollment=True,
            ),
            0, 1,
        )

    def test_12_single_item_enrollment_only(self):

        self.assert_allocation(
            self.allocate(1, 0, 10),
            0, 1,
        )

    def test_13_single_item_approval_fallback(self):

        self.assert_allocation(
            self.allocate(
                1, 10, 0,
                prefer_enrollment=True,
            ),
            1, 0,
        )

    def test_14_single_item_empty(self):

        self.assert_allocation(
            self.allocate(1, 0, 0),
            0, 0,
        )

    def test_15_maximum_batch(self):

        self.assert_allocation(
            self.allocate(1000, 2000, 2000),
            800, 200,
        )

    def test_16_invalid_batch_limits(self):

        for limit in (0, -1, 1001, True, 2.5, "50"):

            with self.subTest(limit=limit):

                with self.assertRaises(ValueError):

                    self.allocate(limit, 10, 10)

    def test_17_invalid_approval_counts(self):

        for value in (-1, True, 1.5, "10"):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    self.allocate(50, value, 10)

    def test_18_invalid_enrollment_counts(self):

        for value in (-1, True, 1.5, "10"):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    self.allocate(50, 10, value)

    def test_19_invalid_priority(self):

        with self.assertRaises(ValueError):

            self.allocate(
                1, 10, 10,
                prefer_enrollment="yes",
            )

    def test_20_allocation_invariants(self):

        for limit in (1, 2, 3, 5, 10, 50, 100, 1000):

            for approvals in (0, 1, 3, 10, 50, 2000):

                for enrollments in (0, 1, 3, 10, 50, 2000):

                    result = self.allocate(
                        limit,
                        approvals,
                        enrollments,
                    )

                    self.assertLessEqual(
                        result.total, limit
                    )

                    self.assertLessEqual(
                        result.approvals, approvals
                    )

                    self.assertLessEqual(
                        result.enrollments, enrollments
                    )

                    self.assertGreaterEqual(
                        result.approvals, 0
                    )

                    self.assertGreaterEqual(
                        result.enrollments, 0
                    )

                    self.assertEqual(
                        result.total,
                        min(
                            limit,
                            approvals + enrollments,
                        ),
                    )

                    if (
                        limit >= 2
                        and approvals > 0
                        and enrollments > 0
                    ):

                        self.assertGreater(
                            result.approvals, 0
                        )

                        self.assertGreater(
                            result.enrollments, 0
                        )


if __name__ == "__main__":

    unittest.main()
