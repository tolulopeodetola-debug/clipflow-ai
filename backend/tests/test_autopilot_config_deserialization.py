import copy
import json
import unittest

from dataclasses import replace

from app.services.autopilot_config import (
    AdaptiveReviewConfiguration,
    AutopilotConfiguration,
    AutopilotConfigurationError,
    calculate_review_window_minutes,
    deserialize_autopilot_configuration,
    get_default_autopilot_configuration,
)


class TestAutopilotConfigDeserialization(
    unittest.TestCase
):

    def setUp(self):
        self.configuration = (
            get_default_autopilot_configuration()
        )

        self.payload = self.configuration.to_dict()

    def deserialize(self, payload=None):
        return deserialize_autopilot_configuration(
            self.payload if payload is None else payload
        )

    def test_default_round_trip(self):
        self.assertEqual(
            self.deserialize(),
            self.configuration,
        )

    def test_json_round_trip(self):
        payload = json.loads(
            json.dumps(self.payload)
        )

        self.assertEqual(
            self.deserialize(payload),
            self.configuration,
        )

    def test_custom_configuration_round_trip(self):
        configuration = replace(
            self.configuration,
            daily_unique_clip_target=75,
            worker_poll_seconds=45,
            review=AdaptiveReviewConfiguration(
                exceptional_review_minutes=15,
                high_review_minutes=45,
                standard_review_minutes=120,
                maximum_review_minutes=180,
            ),
        )

        self.assertEqual(
            self.deserialize(configuration.to_dict()),
            configuration,
        )

    def test_returns_configuration_instance(self):
        self.assertIsInstance(
            self.deserialize(),
            AutopilotConfiguration,
        )

    def test_returns_review_instance(self):
        self.assertIsInstance(
            self.deserialize().review,
            AdaptiveReviewConfiguration,
        )

    def test_rejects_non_object_payloads(self):
        for value in (
            None, [], "", 1, True, 3.5
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    deserialize_autopilot_configuration(
                        value
                    )

    def test_rejects_empty_configuration(self):
        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize({})

    def test_rejects_missing_top_level_fields(self):
        for field in self.payload:
            with self.subTest(field=field):
                payload = copy.deepcopy(self.payload)
                del payload[field]

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize(payload)

    def test_rejects_unknown_top_level_field(self):
        self.payload["unknown_setting"] = True

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_unsupported_schema_versions(self):
        for version in (
            "2.0", "0.9", 1.0, None, True
        ):
            with self.subTest(version=version):
                self.payload["schema_version"] = version

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize()

    def test_rejects_invalid_review_object(self):
        for value in (
            None, [], "", 1, True
        ):
            with self.subTest(value=value):
                self.payload["review"] = value

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize()

    def test_rejects_missing_review_fields(self):
        for field in self.payload["review"]:
            with self.subTest(field=field):
                payload = copy.deepcopy(self.payload)
                del payload["review"][field]

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize(payload)

    def test_rejects_unknown_review_field(self):
        self.payload["review"]["unknown"] = 30

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_invalid_boolean_values(self):
        fields = [
            key
            for key, value in self.payload.items()
            if type(value) is bool
        ]

        for field in fields:
            for value in ("true", 1, 0, None):
                with self.subTest(
                    field=field,
                    value=value,
                ):
                    payload = copy.deepcopy(
                        self.payload
                    )

                    payload[field] = value

                    with self.assertRaises(
                        AutopilotConfigurationError
                    ):
                        self.deserialize(payload)

    def test_rejects_unsafe_protection_settings(self):
        unsafe_settings = {
            "protect_rejected_clips": False,
            "protect_manually_held_clips": False,
            "revalidate_eligibility_at_deadline": False,
            "restart_recovery_enabled": False,
            "bypass_missing_evidence": True,
        }

        for field, value in unsafe_settings.items():
            with self.subTest(field=field):
                payload = copy.deepcopy(self.payload)
                payload[field] = value

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize(payload)

    def test_rejects_invalid_operating_mode(self):
        self.payload["operating_mode"] = "unrestricted"

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_invalid_daily_target(self):
        for value in (
            0, -1, 10001, 50.5, True, "50"
        ):
            with self.subTest(value=value):
                self.payload[
                    "daily_unique_clip_target"
                ] = value

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize()

    def test_rejects_invalid_poll_interval(self):
        for value in (
            0, -1, 301, True, "30"
        ):
            with self.subTest(value=value):
                self.payload[
                    "worker_poll_seconds"
                ] = value

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize()

    def test_rejects_review_window_above_three_hours(self):
        self.payload["review"][
            "maximum_review_minutes"
        ] = 181

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_invalid_review_duration_order(self):
        self.payload["review"][
            "exceptional_review_minutes"
        ] = 90

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_invalid_score_threshold_order(self):
        self.payload["review"][
            "exceptional_score_threshold"
        ] = 80

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_rejects_nonfinite_thresholds(self):
        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
        ):
            with self.subTest(value=value):
                self.payload["review"][
                    "exceptional_score_threshold"
                ] = value

                with self.assertRaises(
                    AutopilotConfigurationError
                ):
                    self.deserialize()

    def test_rejects_conflicting_approval_settings(self):
        self.payload["human_review_required"] = True
        self.payload["automatic_approval_enabled"] = True

        with self.assertRaises(
            AutopilotConfigurationError
        ):
            self.deserialize()

    def test_accepts_disabled_autopilot(self):
        self.payload["enabled"] = False

        self.assertFalse(
            self.deserialize().enabled
        )

    def test_accepts_mandatory_human_review(self):
        self.payload["human_review_required"] = True
        self.payload["automatic_approval_enabled"] = False

        configuration = self.deserialize()

        self.assertTrue(
            configuration.human_review_required
        )

        self.assertFalse(
            configuration.automatic_approval_enabled
        )

    def test_input_is_not_modified(self):
        original = copy.deepcopy(self.payload)

        self.deserialize()

        self.assertEqual(
            self.payload,
            original,
        )

    def test_deserialized_configuration_is_independent(self):
        configuration = self.deserialize()

        self.payload["review"][
            "exceptional_review_minutes"
        ] = 15

        self.assertEqual(
            configuration.review.exceptional_review_minutes,
            30,
        )

    def test_adaptive_review_window_integration(self):
        configuration = self.deserialize()

        for score, expected in (
            (100, 30),
            (90, 30),
            (89.9, 60),
            (85, 60),
            (84.9, 180),
            (80, 180),
        ):
            with self.subTest(score=score):
                self.assertEqual(
                    calculate_review_window_minutes(
                        overall_score=score,
                        eligibility_status="eligible",
                        configuration=configuration,
                    ),
                    expected,
                )

    def test_missing_evidence_prevents_review_window(self):
        self.assertIsNone(
            calculate_review_window_minutes(
                overall_score=None,
                eligibility_status="insufficient_evidence",
                configuration=self.deserialize(),
            )
        )

    def test_disabled_autopilot_prevents_review_window(self):
        self.payload["enabled"] = False

        self.assertIsNone(
            calculate_review_window_minutes(
                overall_score=95,
                eligibility_status="eligible",
                configuration=self.deserialize(),
            )
        )

    def test_mandatory_review_prevents_automatic_window(self):
        self.payload["human_review_required"] = True
        self.payload["automatic_approval_enabled"] = False

        self.assertIsNone(
            calculate_review_window_minutes(
                overall_score=95,
                eligibility_status="eligible",
                configuration=self.deserialize(),
            )
        )


if __name__ == "__main__":
    unittest.main()
