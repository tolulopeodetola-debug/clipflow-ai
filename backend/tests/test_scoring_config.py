import unittest

from app.services.scoring_config import (
    SCORING_DIMENSIONS,
    ScoringConfigurationError,
    get_default_scoring_configuration,
    validate_scoring_configuration,
    validate_weights,
    validate_thresholds,
    validate_number,
)


class ScoringConfigurationTests(unittest.TestCase):

    def setUp(self):

        self.config = (
            get_default_scoring_configuration()
        )

    def test_default_configuration(self):

        self.assertEqual(
            len(self.config.weights),
            8,
        )

        self.assertEqual(
            len(self.config.thresholds),
            8,
        )

        self.assertEqual(
            sum(self.config.weights.values()),
            100,
        )

        self.assertEqual(
            self.config.minimum_overall_score,
            80,
        )

        self.assertEqual(
            self.config.minimum_confidence,
            70,
        )

    def test_all_dimensions_present(self):

        self.assertEqual(
            set(self.config.weights),
            set(SCORING_DIMENSIONS),
        )

        self.assertEqual(
            set(self.config.thresholds),
            set(SCORING_DIMENSIONS),
        )

    def test_missing_weight_dimension(self):

        weights = dict(self.config.weights)

        del weights["engagement"]

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_unknown_weight_dimension(self):

        weights = dict(self.config.weights)

        weights["unknown"] = 10

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_missing_threshold_dimension(self):

        thresholds = dict(
            self.config.thresholds
        )

        del thresholds["virality"]

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_thresholds(thresholds)

    def test_unknown_threshold_dimension(self):

        thresholds = dict(
            self.config.thresholds
        )

        thresholds["unknown"] = 80

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_thresholds(thresholds)

    def test_weights_above_100_total(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 30

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_weights_below_100_total(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 10

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_negative_weight(self):

        weights = dict(self.config.weights)

        weights["engagement"] = -1

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_weight_above_100(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 101

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_weights(weights)

    def test_zero_weight_allowed(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 0
        weights["virality"] = 40

        result = validate_weights(weights)

        self.assertEqual(
            result["engagement"],
            0,
        )

    def test_fractional_weights_allowed(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 20.5
        weights["virality"] = 19.5

        result = validate_weights(weights)

        self.assertEqual(
            result["engagement"],
            20.5,
        )

    def test_invalid_thresholds(self):

        for value in [-1, 101]:

            with self.subTest(value=value):

                thresholds = dict(
                    self.config.thresholds
                )

                thresholds["hook"] = value

                with self.assertRaises(
                    ScoringConfigurationError
                ):
                    validate_thresholds(
                        thresholds
                    )

    def test_invalid_numeric_types(self):

        invalid_values = [
            True,
            False,
            "80",
            None,
            [],
            {},
        ]

        for value in invalid_values:

            with self.subTest(value=value):

                with self.assertRaises(
                    ScoringConfigurationError
                ):
                    validate_number(
                        value,
                        "test",
                    )

    def test_non_finite_numbers(self):

        for value in [
            float("nan"),
            float("inf"),
            float("-inf"),
        ]:

            with self.subTest(value=value):

                with self.assertRaises(
                    ScoringConfigurationError
                ):
                    validate_number(
                        value,
                        "test",
                    )

    def test_numeric_boundaries(self):

        self.assertEqual(
            validate_number(0, "test"),
            0,
        )

        self.assertEqual(
            validate_number(100, "test"),
            100,
        )

    def test_invalid_overall_score(self):

        data = self.config.to_dict()

        data["minimum_overall_score"] = 101

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_scoring_configuration(
                **data
            )

    def test_invalid_confidence(self):

        data = self.config.to_dict()

        data["minimum_confidence"] = -1

        with self.assertRaises(
            ScoringConfigurationError
        ):
            validate_scoring_configuration(
                **data
            )

    def test_invalid_mapping(self):

        for value in [
            None,
            [],
            "invalid",
            100,
        ]:

            with self.subTest(value=value):

                with self.assertRaises(
                    ScoringConfigurationError
                ):
                    validate_weights(value)

    def test_input_not_mutated(self):

        weights = dict(self.config.weights)

        original = dict(weights)

        result = validate_weights(weights)

        result["engagement"] = 999

        self.assertEqual(
            weights,
            original,
        )

    def test_independent_defaults(self):

        first = (
            get_default_scoring_configuration()
        )

        second = (
            get_default_scoring_configuration()
        )

        first.weights["engagement"] = 999

        self.assertEqual(
            second.weights["engagement"],
            20,
        )

    def test_serialized_configuration_independent(self):

        data = self.config.to_dict()

        data["weights"]["engagement"] = 999

        self.assertEqual(
            self.config.weights["engagement"],
            20,
        )

    def test_configuration_round_trip(self):

        data = self.config.to_dict()

        restored = (
            validate_scoring_configuration(
                **data
            )
        )

        self.assertEqual(
            restored.to_dict(),
            data,
        )

    def test_custom_configuration(self):

        weights = dict(self.config.weights)

        weights["engagement"] = 25
        weights["virality"] = 15

        thresholds = dict(
            self.config.thresholds
        )

        thresholds["engagement"] = 90

        result = (
            validate_scoring_configuration(
                weights=weights,
                thresholds=thresholds,
                minimum_overall_score=85,
                minimum_confidence=75,
            )
        )

        self.assertEqual(
            result.weights["engagement"],
            25,
        )

        self.assertEqual(
            result.thresholds["engagement"],
            90,
        )

        self.assertEqual(
            result.minimum_overall_score,
            85,
        )

        self.assertEqual(
            result.minimum_confidence,
            75,
        )


if __name__ == "__main__":

    unittest.main()
