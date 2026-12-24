import unittest

from pydantic import ValidationError

from app.services.scoring_config import (
    SCORING_DIMENSIONS,
    ScoringConfigurationError,
    get_default_scoring_configuration,
    validate_scoring_configuration,
)

from app.services.scoring_contracts import (
    ScoringAssessment,
    DimensionAssessment,
    ScoringEvidence,
)

from app.services.scoring_calculator import (
    calculate_weighted_scores,
    WeightedScoringResult,
)


class WeightedScoringTests(unittest.TestCase):

    def setUp(self):

        self.configuration = (
            get_default_scoring_configuration()
        )

    def make_assessment(
        self,
        scores=None,
        confidences=None,
    ):

        if scores is None:

            scores = {
                name: 85
                for name in SCORING_DIMENSIONS
            }

        if confidences is None:

            confidences = {
                name: 80
                for name in SCORING_DIMENSIONS
            }

        dimensions = {}

        for name in SCORING_DIMENSIONS:

            score = scores[name]

            dimensions[name] = DimensionAssessment(
                score=score,
                confidence=(
                    confidences[name]
                    if score is not None
                    else None
                ),
                reasoning="Synthetic test assessment.",
                evidence=(
                    [
                        ScoringEvidence(
                            source="transcript",
                            description="Synthetic evidence.",
                        )
                    ]
                    if score is not None
                    else []
                ),
            )

        return ScoringAssessment(
            scoring_stage="preliminary",
            dimensions=dimensions,
            reasoning="Synthetic scoring test.",
        )

    def calculate(
        self,
        scores=None,
        confidences=None,
    ):

        return calculate_weighted_scores(
            self.make_assessment(
                scores=scores,
                confidences=confidences,
            ),
            self.configuration,
        )

    def test_uniform_scores(self):

        result = self.calculate()

        self.assertAlmostEqual(
            result.overall_score,
            85,
        )

    def test_uniform_confidence(self):

        result = self.calculate()

        self.assertAlmostEqual(
            result.confidence_score,
            80,
        )

    def test_weighted_score(self):

        scores = dict(zip(
            SCORING_DIMENSIONS,
            [90, 85, 80, 82, 85, 95, 85, 90],
        ))

        result = self.calculate(scores=scores)

        self.assertAlmostEqual(
            result.overall_score,
            86.05,
        )

    def test_weighted_confidence(self):

        confidences = dict(zip(
            SCORING_DIMENSIONS,
            [90, 80, 70, 60, 80, 90, 70, 100],
        ))

        result = self.calculate(
            confidences=confidences
        )

        self.assertAlmostEqual(
            result.confidence_score,
            79,
        )

    def test_score_contributions(self):

        result = self.calculate()

        self.assertAlmostEqual(
            result.score_contributions["engagement"],
            17,
        )

        self.assertAlmostEqual(
            result.score_contributions["trending"],
            12.75,
        )

        self.assertAlmostEqual(
            sum(result.score_contributions.values()),
            result.overall_score,
        )

    def test_confidence_contributions(self):

        result = self.calculate()

        self.assertAlmostEqual(
            result.confidence_contributions[
                "engagement"
            ],
            16,
        )

        self.assertAlmostEqual(
            sum(
                result.confidence_contributions.values()
            ),
            result.confidence_score,
        )

    def test_complete_evidence_coverage(self):

        result = self.calculate()

        self.assertEqual(
            result.evidence_coverage,
            100,
        )

        self.assertTrue(result.is_complete)

        self.assertEqual(
            len(result.available_dimensions),
            8,
        )

    def test_missing_trending_score(self):

        scores = {
            name: 85
            for name in SCORING_DIMENSIONS
        }

        scores["trending"] = None

        result = self.calculate(scores=scores)

        self.assertIsNone(result.overall_score)

        self.assertIsNone(result.confidence_score)

        self.assertEqual(
            result.missing_dimensions,
            ["trending"],
        )

        self.assertAlmostEqual(
            result.evidence_coverage,
            85,
        )

        self.assertFalse(result.is_complete)

    def test_multiple_missing_dimensions(self):

        scores = {
            name: 85
            for name in SCORING_DIMENSIONS
        }

        scores["trending"] = None
        scores["views"] = None

        result = self.calculate(scores=scores)

        self.assertIsNone(result.overall_score)

        self.assertAlmostEqual(
            result.evidence_coverage,
            70,
        )

        self.assertEqual(
            result.missing_dimensions,
            ["trending", "views"],
        )

    def test_all_dimensions_missing(self):

        scores = {
            name: None
            for name in SCORING_DIMENSIONS
        }

        result = self.calculate(scores=scores)

        self.assertIsNone(result.overall_score)

        self.assertIsNone(result.confidence_score)

        self.assertEqual(
            result.evidence_coverage,
            0,
        )

        self.assertEqual(
            len(result.missing_dimensions),
            8,
        )

    def test_missing_contributions_are_null(self):

        scores = {
            name: 85
            for name in SCORING_DIMENSIONS
        }

        scores["views"] = None

        result = self.calculate(scores=scores)

        self.assertIsNone(
            result.score_contributions["views"]
        )

        self.assertIsNone(
            result.confidence_contributions["views"]
        )

    def test_zero_scores_are_not_missing(self):

        scores = {
            name: 0
            for name in SCORING_DIMENSIONS
        }

        result = self.calculate(scores=scores)

        self.assertEqual(
            result.overall_score,
            0,
        )

        self.assertEqual(
            result.evidence_coverage,
            100,
        )

        self.assertTrue(result.is_complete)

    def test_maximum_scores(self):

        scores = {
            name: 100
            for name in SCORING_DIMENSIONS
        }

        result = self.calculate(
            scores=scores,
            confidences=scores,
        )

        self.assertAlmostEqual(
            result.overall_score,
            100,
        )

        self.assertAlmostEqual(
            result.confidence_score,
            100,
        )

    def test_custom_policy_weights(self):

        data = self.configuration.to_dict()

        data["weights"] = {
            name: 0
            for name in SCORING_DIMENSIONS
        }

        data["weights"]["engagement"] = 100

        configuration = (
            validate_scoring_configuration(**data)
        )

        scores = {
            name: 50
            for name in SCORING_DIMENSIONS
        }

        scores["engagement"] = 95

        result = calculate_weighted_scores(
            self.make_assessment(scores=scores),
            configuration,
        )

        self.assertAlmostEqual(
            result.overall_score,
            95,
        )

    def test_zero_weight_missing_dimension(self):

        data = self.configuration.to_dict()

        data["weights"]["engagement"] = 0
        data["weights"]["virality"] = 40

        configuration = (
            validate_scoring_configuration(**data)
        )

        scores = {
            name: 85
            for name in SCORING_DIMENSIONS
        }

        scores["engagement"] = None

        result = calculate_weighted_scores(
            self.make_assessment(scores=scores),
            configuration,
        )

        self.assertIsNone(result.overall_score)

        self.assertEqual(
            result.evidence_coverage,
            100,
        )

        self.assertFalse(result.is_complete)

    def test_fractional_weights(self):

        data = self.configuration.to_dict()

        data["weights"]["engagement"] = 20.5
        data["weights"]["virality"] = 19.5

        configuration = (
            validate_scoring_configuration(**data)
        )

        scores = {
            name: 80
            for name in SCORING_DIMENSIONS
        }

        scores["engagement"] = 90

        result = calculate_weighted_scores(
            self.make_assessment(scores=scores),
            configuration,
        )

        self.assertAlmostEqual(
            result.overall_score,
            82.05,
        )

    def test_calculation_preserves_precision(self):

        scores = {
            name: 79.9999
            for name in SCORING_DIMENSIONS
        }

        result = self.calculate(scores=scores)

        self.assertAlmostEqual(
            result.overall_score,
            79.9999,
        )

        self.assertLess(
            result.overall_score,
            80,
        )

    def test_mutated_configuration_rejected(self):

        self.configuration.weights[
            "engagement"
        ] = 999

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.calculate()

    def test_mutated_assessment_rejected(self):

        assessment = self.make_assessment()

        del assessment.dimensions["hook"]

        with self.assertRaises(ValidationError):

            calculate_weighted_scores(
                assessment,
                self.configuration,
            )

    def test_removed_evidence_rejected(self):

        assessment = self.make_assessment()

        assessment.dimensions[
            "engagement"
        ].evidence.clear()

        with self.assertRaises(ValidationError):

            calculate_weighted_scores(
                assessment,
                self.configuration,
            )

    def test_inputs_not_mutated(self):

        assessment = self.make_assessment()

        original_assessment = (
            assessment.model_dump()
        )

        original_configuration = (
            self.configuration.to_dict()
        )

        calculate_weighted_scores(
            assessment,
            self.configuration,
        )

        self.assertEqual(
            assessment.model_dump(),
            original_assessment,
        )

        self.assertEqual(
            self.configuration.to_dict(),
            original_configuration,
        )

    def test_deterministic_calculation(self):

        assessment = self.make_assessment()

        first = calculate_weighted_scores(
            assessment,
            self.configuration,
        )

        second = calculate_weighted_scores(
            assessment,
            self.configuration,
        )

        self.assertEqual(
            first.model_dump(),
            second.model_dump(),
        )

    def test_result_serialization(self):

        result = self.calculate()

        restored = (
            WeightedScoringResult.model_validate_json(
                result.model_dump_json()
            )
        )

        self.assertEqual(
            restored.model_dump(),
            result.model_dump(),
        )


if __name__ == "__main__":

    unittest.main()
