import unittest

from app.services.scoring_config import (
    SCORING_DIMENSIONS,
    get_default_scoring_configuration,
    validate_scoring_configuration,
    ScoringConfigurationError,
)

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringAssessment,
    DimensionAssessment,
    ScoringEvidence,
    EligibilityStatus,
)

from app.services.scoring_evaluator import (
    evaluate_scoring,
    meets_threshold,
)


class ScoringEvaluatorTests(unittest.TestCase):

    def setUp(self):

        self.configuration = (
            get_default_scoring_configuration()
        )

    def make_input(
        self,
        stage="final",
        quality_status="passed",
    ):

        data = {
            "workspace_id": "test-workspace",
            "source_candidate_id": "test-candidate",
            "scoring_stage": stage,
            "title": "Synthetic test clip",
            "transcript": "Synthetic transcript.",
            "start_seconds": 10,
            "end_seconds": 55,
        }

        if stage == "final":

            data["clip_asset_id"] = "test-clip"

            data["quality_status"] = quality_status

        return ScoringInput(**data)

    def make_assessment(
        self,
        stage="final",
        scores=None,
        confidence=85,
    ):

        if scores is None:

            scores = {
                name: 85
                for name in SCORING_DIMENSIONS
            }

        dimensions = {}

        for name in SCORING_DIMENSIONS:

            score = scores[name]

            dimensions[name] = DimensionAssessment(
                score=score,
                confidence=(
                    confidence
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
            scoring_stage=stage,
            dimensions=dimensions,
            reasoning="Synthetic eligibility test.",
        )

    def scores(self, **changes):

        scores = {
            name: 85
            for name in SCORING_DIMENSIONS
        }

        scores.update(changes)

        return scores

    def evaluate(
        self,
        stage="final",
        quality_status="passed",
        scores=None,
        confidence=85,
        configuration=None,
    ):

        if configuration is None:

            configuration = self.configuration

        return evaluate_scoring(
            self.make_input(
                stage=stage,
                quality_status=quality_status,
            ),
            self.make_assessment(
                stage=stage,
                scores=scores,
                confidence=confidence,
            ),
            configuration,
        )

    def test_final_eligible(self):

        result = self.evaluate()

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.ELIGIBLE,
        )

        self.assertEqual(result.blockers, [])

        self.assertEqual(
            result.missing_dimensions,
            [],
        )

    def test_preliminary_pending(self):

        result = self.evaluate(
            stage="preliminary"
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.PENDING,
        )

    def test_preliminary_never_eligible(self):

        result = self.evaluate(
            stage="preliminary",
            scores={
                name: 100
                for name in SCORING_DIMENSIONS
            },
            confidence=100,
        )

        self.assertNotEqual(
            result.eligibility_status,
            EligibilityStatus.ELIGIBLE,
        )

    def test_quality_failure_blocks(self):

        result = self.evaluate(
            quality_status="failed",
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

        self.assertIn(
            "quality_control_failed",
            result.blockers,
        )

    def test_quality_warnings_allowed(self):

        result = self.evaluate(
            quality_status="passed_with_warnings",
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.ELIGIBLE,
        )

    def test_individual_threshold_blocks(self):

        result = self.evaluate(
            scores=self.scores(hook=79),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

        self.assertIn(
            "dimension_below_threshold:hook",
            result.blockers,
        )

    def test_high_overall_cannot_override_dimension(self):

        scores = {
            name: 100
            for name in SCORING_DIMENSIONS
        }

        scores["uniqueness"] = 69

        result = self.evaluate(scores=scores)

        self.assertGreater(
            result.overall_score,
            90,
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

    def test_multiple_dimension_failures(self):

        result = self.evaluate(
            scores=self.scores(
                engagement=70,
                virality=70,
                hook=70,
            ),
        )

        for name in [
            "engagement",
            "virality",
            "hook",
        ]:

            self.assertIn(
                f"dimension_below_threshold:{name}",
                result.blockers,
            )

    def test_overall_threshold_blocks(self):

        result = self.evaluate(
            scores=dict(
                self.configuration.thresholds
            ),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

        self.assertEqual(
            result.blockers,
            ["overall_score_below_threshold"],
        )

    def test_confidence_threshold_blocks(self):

        result = self.evaluate(
            confidence=69,
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

        self.assertIn(
            "confidence_below_threshold",
            result.blockers,
        )

    def test_exact_thresholds_pass(self):

        result = self.evaluate(
            scores={
                name: 80
                for name in SCORING_DIMENSIONS
            },
            confidence=70,
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.ELIGIBLE,
        )

    def test_missing_trending_evidence(self):

        result = self.evaluate(
            scores=self.scores(trending=None),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.INSUFFICIENT_EVIDENCE,
        )

        self.assertIsNone(
            result.overall_score
        )

        self.assertEqual(
            result.missing_dimensions,
            ["trending"],
        )

    def test_missing_multiple_dimensions(self):

        result = self.evaluate(
            scores=self.scores(
                trending=None,
                views=None,
            ),
        )

        self.assertEqual(
            result.missing_dimensions,
            ["trending", "views"],
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.INSUFFICIENT_EVIDENCE,
        )

    def test_all_evidence_missing(self):

        result = self.evaluate(
            scores={
                name: None
                for name in SCORING_DIMENSIONS
            },
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.INSUFFICIENT_EVIDENCE,
        )

        self.assertEqual(
            len(result.missing_dimensions),
            8,
        )

    def test_known_failure_precedes_missing_evidence(self):

        result = self.evaluate(
            scores=self.scores(
                trending=None,
                hook=50,
            ),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

        self.assertIn(
            "dimension_below_threshold:hook",
            result.blockers,
        )

        self.assertIn(
            "trending",
            result.missing_dimensions,
        )

    def test_quality_failure_precedes_missing_evidence(self):

        result = self.evaluate(
            quality_status="failed",
            scores=self.scores(views=None),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

    def test_missing_evidence_not_zero(self):

        result = self.evaluate(
            scores=self.scores(views=None),
        )

        self.assertNotIn(
            "dimension_below_threshold:views",
            result.blockers,
        )

        self.assertNotIn(
            "overall_score_below_threshold",
            result.blockers,
        )

    def test_zero_score_is_a_known_failure(self):

        result = self.evaluate(
            scores=self.scores(hook=0),
        )

        self.assertIn(
            "dimension_below_threshold:hook",
            result.blockers,
        )

    def test_custom_overall_threshold(self):

        data = self.configuration.to_dict()

        data["minimum_overall_score"] = 90

        configuration = (
            validate_scoring_configuration(**data)
        )

        result = self.evaluate(
            configuration=configuration,
        )

        self.assertIn(
            "overall_score_below_threshold",
            result.blockers,
        )

    def test_custom_dimension_threshold(self):

        data = self.configuration.to_dict()

        data["thresholds"]["engagement"] = 95

        configuration = (
            validate_scoring_configuration(**data)
        )

        result = self.evaluate(
            configuration=configuration,
        )

        self.assertIn(
            "dimension_below_threshold:engagement",
            result.blockers,
        )

    def test_custom_confidence_threshold(self):

        data = self.configuration.to_dict()

        data["minimum_confidence"] = 90

        configuration = (
            validate_scoring_configuration(**data)
        )

        result = self.evaluate(
            configuration=configuration,
        )

        self.assertIn(
            "confidence_below_threshold",
            result.blockers,
        )

    def test_zero_weight_threshold_still_applies(self):

        data = self.configuration.to_dict()

        data["weights"]["engagement"] = 0

        data["weights"]["virality"] = 40

        configuration = (
            validate_scoring_configuration(**data)
        )

        result = self.evaluate(
            scores=self.scores(engagement=50),
            configuration=configuration,
        )

        self.assertIn(
            "dimension_below_threshold:engagement",
            result.blockers,
        )

    def test_stage_mismatch_rejected(self):

        with self.assertRaises(ValueError):

            evaluate_scoring(
                self.make_input(stage="final"),
                self.make_assessment(
                    stage="preliminary"
                ),
                self.configuration,
            )

    def test_mutated_configuration_rejected(self):

        self.configuration.thresholds[
            "engagement"
        ] = 999

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.evaluate()

    def test_threshold_precision(self):

        self.assertTrue(
            meets_threshold(80, 80)
        )

        self.assertTrue(
            meets_threshold(
                79.99999999999999,
                80,
            )
        )

        self.assertFalse(
            meets_threshold(
                79.9999,
                80,
            )
        )

    def test_no_premature_rounding(self):

        result = self.evaluate(
            scores=self.scores(
                engagement=79.9999,
            ),
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

    def test_deterministic_evaluation(self):

        first = self.evaluate()

        second = self.evaluate()

        self.assertEqual(
            first.model_dump(),
            second.model_dump(),
        )

    def test_inputs_not_mutated(self):

        scoring_input = self.make_input()

        assessment = self.make_assessment()

        before_input = scoring_input.model_dump()

        before_assessment = assessment.model_dump()

        before_configuration = (
            self.configuration.to_dict()
        )

        evaluate_scoring(
            scoring_input,
            assessment,
            self.configuration,
        )

        self.assertEqual(
            scoring_input.model_dump(),
            before_input,
        )

        self.assertEqual(
            assessment.model_dump(),
            before_assessment,
        )

        self.assertEqual(
            self.configuration.to_dict(),
            before_configuration,
        )


if __name__ == "__main__":

    unittest.main()
