import json
import unittest

from dataclasses import FrozenInstanceError, replace

from app.services.autopilot_config import (
    AUTOPILOT_CONFIG_VERSION,
    AdaptiveReviewConfiguration,
    AutopilotConfiguration,
    AutopilotConfigurationError,
    calculate_review_window_minutes,
    get_default_autopilot_configuration,
)


class AutopilotConfigurationTests(unittest.TestCase):

    def setUp(self):
        self.config = (
            get_default_autopilot_configuration()
        )

    def test_default_operating_mode(self):
        self.assertEqual(
            self.config.operating_mode,
            "hybrid",
        )

    def test_default_autopilot_enabled(self):
        self.assertTrue(self.config.enabled)

    def test_default_human_review_optional(self):
        self.assertFalse(
            self.config.human_review_required
        )

    def test_default_adaptive_review_enabled(self):
        self.assertTrue(
            self.config.adaptive_review_enabled
        )

    def test_default_daily_target(self):
        self.assertEqual(
            self.config.daily_unique_clip_target,
            50,
        )

    def test_default_worker_polling(self):
        self.assertEqual(
            self.config.worker_poll_seconds,
            30,
        )

    def test_default_automatic_operations(self):
        self.assertTrue(
            self.config.automatic_approval_enabled
        )
        self.assertTrue(
            self.config.automatic_queue_handoff_enabled
        )
        self.assertTrue(
            self.config.automatic_retries_enabled
        )

    def test_default_review_thresholds(self):
        self.assertEqual(
            self.config.review.exceptional_score_threshold,
            90,
        )
        self.assertEqual(
            self.config.review.high_score_threshold,
            85,
        )

    def test_default_review_durations(self):
        review = self.config.review

        self.assertEqual(
            review.exceptional_review_minutes,
            30,
        )
        self.assertEqual(
            review.high_review_minutes,
            60,
        )
        self.assertEqual(
            review.standard_review_minutes,
            180,
        )
        self.assertEqual(
            review.maximum_review_minutes,
            180,
        )

    def test_default_safety_protections(self):
        self.assertTrue(
            self.config.protect_rejected_clips
        )
        self.assertTrue(
            self.config.protect_manually_held_clips
        )
        self.assertTrue(
            self.config.revalidate_eligibility_at_deadline
        )
        self.assertTrue(
            self.config.restart_recovery_enabled
        )
        self.assertFalse(
            self.config.bypass_missing_evidence
        )

    def test_invalid_operating_mode(self):
        for value in ("manual", "full", "", None):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    replace(
                        self.config,
                        operating_mode=value,
                    )

    def test_invalid_boolean_values(self):
        for value in (1, 0, "true", None):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    replace(
                        self.config,
                        enabled=value,
                    )

    def test_invalid_daily_targets(self):
        for value in (
            0, -1, True, 50.5, "50", 10001
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    replace(
                        self.config,
                        daily_unique_clip_target=value,
                    )

    def test_invalid_polling_intervals(self):
        for value in (
            0, -1, True, 30.5, "30", 301
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    replace(
                        self.config,
                        worker_poll_seconds=value,
                    )

    def test_invalid_review_configuration(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                review={},
            )

    def test_mandatory_rejection_protection(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                protect_rejected_clips=False,
            )

    def test_mandatory_hold_protection(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                protect_manually_held_clips=False,
            )

    def test_mandatory_eligibility_revalidation(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                revalidate_eligibility_at_deadline=False,
            )

    def test_mandatory_restart_recovery(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                restart_recovery_enabled=False,
            )

    def test_missing_evidence_bypass_forbidden(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                bypass_missing_evidence=True,
            )

    def test_conflicting_human_review_configuration(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            replace(
                self.config,
                human_review_required=True,
            )

    def test_configuration_is_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.config.enabled = False

    def test_nested_configuration_is_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.config.review.high_review_minutes = 20

    def test_serialization(self):
        payload = self.config.to_dict()

        self.assertEqual(
            payload["schema_version"],
            AUTOPILOT_CONFIG_VERSION,
        )

        self.assertEqual(
            payload["daily_unique_clip_target"],
            50,
        )

        self.assertEqual(
            payload["review"]["maximum_review_minutes"],
            180,
        )

        json.dumps(payload, allow_nan=False)

    def test_serialized_configuration_is_detached(self):
        payload = self.config.to_dict()

        payload["enabled"] = False
        payload["review"]["high_review_minutes"] = 10

        self.assertTrue(self.config.enabled)

        self.assertEqual(
            self.config.review.high_review_minutes,
            60,
        )


class AdaptiveReviewConfigurationTests(
    unittest.TestCase
):

    def test_invalid_score_thresholds(self):
        for value in (
            -1, 101, True, "90", None,
            float("nan"), float("inf"),
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    AdaptiveReviewConfiguration(
                        exceptional_score_threshold=value
                    )

    def test_threshold_order(self):
        for value in (85, 80):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    AdaptiveReviewConfiguration(
                        exceptional_score_threshold=value
                    )

    def test_invalid_maximum_review_window(self):
        for value in (0, -1, 181, True, 180.5):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    AdaptiveReviewConfiguration(
                        maximum_review_minutes=value
                    )

    def test_duration_exceeds_maximum(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            AdaptiveReviewConfiguration(
                standard_review_minutes=181
            )

    def test_invalid_duration_types(self):
        for value in (0, -1, True, 30.5, "30"):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    AdaptiveReviewConfiguration(
                        exceptional_review_minutes=value
                    )

    def test_invalid_duration_order(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            AdaptiveReviewConfiguration(
                exceptional_review_minutes=90,
                high_review_minutes=60,
            )

    def test_custom_valid_configuration(self):
        review = AdaptiveReviewConfiguration(
            exceptional_review_minutes=15,
            high_review_minutes=45,
            standard_review_minutes=120,
            maximum_review_minutes=120,
        )

        self.assertEqual(
            review.maximum_review_minutes,
            120,
        )


class ReviewWindowCalculationTests(
    unittest.TestCase
):

    def setUp(self):
        self.config = (
            get_default_autopilot_configuration()
        )

    def calculate(
        self,
        score,
        status="eligible",
        configuration=None,
    ):
        return calculate_review_window_minutes(
            overall_score=score,
            eligibility_status=status,
            configuration=(
                self.config
                if configuration is None
                else configuration
            ),
        )

    def test_exceptional_score_boundaries(self):
        for score in (90, 90.01, 95, 100):
            with self.subTest(score=score):
                self.assertEqual(
                    self.calculate(score),
                    30,
                )

    def test_high_score_boundaries(self):
        for score in (
            85, 85.01, 89.99, 89.999999
        ):
            with self.subTest(score=score):
                self.assertEqual(
                    self.calculate(score),
                    60,
                )

    def test_standard_score_boundaries(self):
        for score in (
            80, 80.01, 84.99, 84.999999
        ):
            with self.subTest(score=score):
                self.assertEqual(
                    self.calculate(score),
                    180,
                )

    def test_eligible_score_under_custom_policy(self):
        self.assertEqual(
            self.calculate(79),
            180,
        )

    def test_blocked_clip_has_no_window(self):
        self.assertIsNone(
            self.calculate(100, "blocked")
        )

    def test_pending_clip_has_no_window(self):
        self.assertIsNone(
            self.calculate(100, "pending")
        )

    def test_insufficient_evidence_has_no_window(self):
        self.assertIsNone(
            self.calculate(
                100,
                "insufficient_evidence",
            )
        )

    def test_missing_score_for_ineligible_clip(self):
        self.assertIsNone(
            self.calculate(
                None,
                "insufficient_evidence",
            )
        )

    def test_missing_score_for_eligible_clip(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.calculate(None)

    def test_invalid_scores(self):
        for score in (
            -1, 101, True, "90",
            float("nan"), float("inf"),
            float("-inf"),
        ):
            with self.subTest(score=score):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.calculate(score)

    def test_invalid_eligibility_status(self):
        for status in ("unknown", "", None):
            with self.subTest(status=status):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.calculate(90, status)

    def test_disabled_autopilot(self):
        config = replace(
            self.config,
            enabled=False,
        )

        self.assertIsNone(
            self.calculate(
                95,
                configuration=config,
            )
        )

    def test_disabled_automatic_approval(self):
        config = replace(
            self.config,
            automatic_approval_enabled=False,
        )

        self.assertIsNone(
            self.calculate(
                95,
                configuration=config,
            )
        )

    def test_mandatory_human_review(self):
        config = replace(
            self.config,
            human_review_required=True,
            automatic_approval_enabled=False,
        )

        self.assertIsNone(
            self.calculate(
                95,
                configuration=config,
            )
        )

    def test_disabled_adaptive_review(self):
        config = replace(
            self.config,
            adaptive_review_enabled=False,
        )

        for score in (80, 85, 90, 100):
            with self.subTest(score=score):
                self.assertEqual(
                    self.calculate(
                        score,
                        configuration=config,
                    ),
                    180,
                )

    def test_custom_review_windows(self):
        review = AdaptiveReviewConfiguration(
            exceptional_review_minutes=15,
            high_review_minutes=45,
            standard_review_minutes=120,
            maximum_review_minutes=120,
        )

        config = replace(
            self.config,
            review=review,
        )

        for score, expected in (
            (95, 15),
            (87, 45),
            (82, 120),
        ):
            with self.subTest(score=score):
                self.assertEqual(
                    self.calculate(
                        score,
                        configuration=config,
                    ),
                    expected,
                )

    def test_invalid_configuration_argument(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            calculate_review_window_minutes(
                overall_score=90,
                eligibility_status="eligible",
                configuration={},
            )

    def test_calculation_does_not_mutate_configuration(self):
        before = self.config.to_dict()

        for score in (80, 85, 90, 100):
            self.calculate(score)

        self.assertEqual(
            before,
            self.config.to_dict(),
        )


if __name__ == "__main__":
    unittest.main()
