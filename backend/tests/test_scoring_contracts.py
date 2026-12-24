import unittest

from pydantic import ValidationError

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringStage,
    EligibilityStatus,
    EvidenceSource,
    ScoringEvidence,
    DimensionAssessment,
    ScoringInput,
    ScoringAssessment,
    ScoringEvaluation,
)


class ScoringContractTests(unittest.TestCase):

    def make_evidence(self):

        return ScoringEvidence(
            source=EvidenceSource.TRANSCRIPT,
            description="Synthetic transcript evidence.",
        )

    def make_dimension(self, score=85):

        return DimensionAssessment(
            score=score,
            confidence=80 if score is not None else None,
            reasoning="Synthetic test assessment.",
            evidence=(
                [self.make_evidence()]
                if score is not None else []
            ),
        )

    def make_dimensions(self):

        return {
            name: self.make_dimension()
            for name in SCORING_DIMENSIONS
        }

    def make_input(self, **changes):

        data = {
            "workspace_id": "test-workspace",
            "source_candidate_id": "test-candidate",
            "scoring_stage": "preliminary",
            "title": "Synthetic test clip",
            "transcript": "Example transcript.",
            "start_seconds": 10,
            "end_seconds": 55,
        }

        data.update(changes)

        return ScoringInput(**data)

    def test_eight_dimensions(self):

        self.assertEqual(
            len(SCORING_DIMENSIONS),
            8,
        )

    def test_valid_evidence(self):

        evidence = self.make_evidence()

        self.assertEqual(
            evidence.source,
            EvidenceSource.TRANSCRIPT,
        )

    def test_empty_evidence_description(self):

        with self.assertRaises(ValidationError):

            ScoringEvidence(
                source="transcript",
                description="   ",
            )

    def test_invalid_evidence_source(self):

        with self.assertRaises(ValidationError):

            ScoringEvidence(
                source="invented_source",
                description="Invalid source.",
            )

    def test_valid_dimension(self):

        dimension = self.make_dimension()

        self.assertEqual(dimension.score, 85)
        self.assertEqual(dimension.confidence, 80)

    def test_missing_score_allowed(self):

        dimension = self.make_dimension(None)

        self.assertIsNone(dimension.score)
        self.assertIsNone(dimension.confidence)

    def test_zero_score_allowed(self):

        dimension = self.make_dimension(0)

        self.assertEqual(dimension.score, 0)

    def test_maximum_score_allowed(self):

        dimension = self.make_dimension(100)

        self.assertEqual(dimension.score, 100)

    def test_invalid_scores_rejected(self):

        for value in [
            -1,
            101,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "85",
        ]:

            with self.subTest(value=value):

                with self.assertRaises(ValidationError):

                    self.make_dimension(value)

    def test_score_requires_evidence(self):

        with self.assertRaises(ValidationError):

            DimensionAssessment(
                score=85,
                confidence=80,
                reasoning="Missing evidence.",
            )

    def test_score_requires_confidence(self):

        with self.assertRaises(ValidationError):

            DimensionAssessment(
                score=85,
                reasoning="Missing confidence.",
                evidence=[self.make_evidence()],
            )

    def test_confidence_requires_score(self):

        with self.assertRaises(ValidationError):

            DimensionAssessment(
                confidence=80,
                reasoning="Missing score.",
            )

    def test_invalid_confidence_rejected(self):

        with self.assertRaises(ValidationError):

            DimensionAssessment(
                score=85,
                confidence=101,
                reasoning="Invalid confidence.",
                evidence=[self.make_evidence()],
            )

    def test_empty_reasoning_rejected(self):

        with self.assertRaises(ValidationError):

            DimensionAssessment(
                reasoning="   ",
            )

    def test_valid_preliminary_input(self):

        result = self.make_input()

        self.assertEqual(
            result.scoring_stage,
            ScoringStage.PRELIMINARY,
        )

        self.assertEqual(
            result.duration_seconds,
            45,
        )

    def test_invalid_timestamps(self):

        for changes in [
            {"start_seconds": -1},
            {"end_seconds": 10},
            {"end_seconds": 5},
            {"end_seconds": float("inf")},
        ]:

            with self.subTest(changes=changes):

                with self.assertRaises(ValidationError):

                    self.make_input(**changes)

    def test_preliminary_rejects_clip_asset(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                clip_asset_id="test-clip",
            )

    def test_preliminary_rejects_quality_status(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                quality_status="passed",
            )

    def test_final_requires_clip_asset(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                scoring_stage="final",
                quality_status="passed",
            )

    def test_final_requires_quality_status(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                scoring_stage="final",
                clip_asset_id="test-clip",
            )

    def test_valid_final_input(self):

        result = self.make_input(
            scoring_stage="final",
            clip_asset_id="test-clip",
            quality_status="passed",
        )

        self.assertEqual(
            result.scoring_stage,
            ScoringStage.FINAL,
        )

    def test_invalid_quality_status(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                scoring_stage="final",
                clip_asset_id="test-clip",
                quality_status="unknown",
            )

    def test_complete_assessment(self):

        result = ScoringAssessment(
            scoring_stage="final",
            dimensions=self.make_dimensions(),
            reasoning="Synthetic complete assessment.",
        )

        self.assertTrue(result.has_complete_scores)

        self.assertEqual(
            len(result.available_dimensions),
            8,
        )

        self.assertEqual(
            result.missing_dimensions,
            [],
        )

    def test_missing_evidence_dimensions(self):

        dimensions = self.make_dimensions()

        dimensions["trending"] = self.make_dimension(None)
        dimensions["views"] = self.make_dimension(None)

        result = ScoringAssessment(
            scoring_stage="preliminary",
            dimensions=dimensions,
            reasoning="External evidence unavailable.",
        )

        self.assertFalse(result.has_complete_scores)

        self.assertEqual(
            result.missing_dimensions,
            ["trending", "views"],
        )

        self.assertEqual(
            len(result.available_dimensions),
            6,
        )

    def test_missing_dimension_rejected(self):

        dimensions = self.make_dimensions()

        del dimensions["hook"]

        with self.assertRaises(ValidationError):

            ScoringAssessment(
                scoring_stage="final",
                dimensions=dimensions,
                reasoning="Missing dimension.",
            )

    def test_unknown_dimension_rejected(self):

        dimensions = self.make_dimensions()

        dimensions["invented"] = self.make_dimension()

        with self.assertRaises(ValidationError):

            ScoringAssessment(
                scoring_stage="final",
                dimensions=dimensions,
                reasoning="Unknown dimension.",
            )

    def test_unknown_input_field_rejected(self):

        with self.assertRaises(ValidationError):

            self.make_input(
                invented_field=True,
            )

    def test_valid_eligible_evaluation(self):

        result = ScoringEvaluation(
            overall_score=85,
            confidence_score=80,
            eligibility_status="eligible",
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.ELIGIBLE,
        )

    def test_eligible_requires_overall_score(self):

        with self.assertRaises(ValidationError):

            ScoringEvaluation(
                confidence_score=80,
                eligibility_status="eligible",
            )

    def test_eligible_requires_confidence(self):

        with self.assertRaises(ValidationError):

            ScoringEvaluation(
                overall_score=85,
                eligibility_status="eligible",
            )

    def test_eligible_rejects_blockers(self):

        with self.assertRaises(ValidationError):

            ScoringEvaluation(
                overall_score=85,
                confidence_score=80,
                eligibility_status="eligible",
                blockers=["Quality check failed."],
            )

    def test_eligible_rejects_missing_dimensions(self):

        with self.assertRaises(ValidationError):

            ScoringEvaluation(
                overall_score=85,
                confidence_score=80,
                eligibility_status="eligible",
                missing_dimensions=["trending"],
            )

    def test_insufficient_evidence_evaluation(self):

        result = ScoringEvaluation(
            eligibility_status="insufficient_evidence",
            missing_dimensions=["views", "trending"],
        )

        self.assertIsNone(result.overall_score)

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.INSUFFICIENT_EVIDENCE,
        )

    def test_blocked_evaluation(self):

        result = ScoringEvaluation(
            overall_score=65,
            confidence_score=80,
            eligibility_status="blocked",
            blockers=["Overall threshold not met."],
        )

        self.assertEqual(
            result.eligibility_status,
            EligibilityStatus.BLOCKED,
        )

    def test_json_serialization(self):

        result = ScoringAssessment(
            scoring_stage="preliminary",
            dimensions=self.make_dimensions(),
            reasoning="Serialization test.",
        )

        restored = ScoringAssessment.model_validate_json(
            result.model_dump_json()
        )

        self.assertEqual(
            result.model_dump(),
            restored.model_dump(),
        )

    def test_independent_evidence_defaults(self):

        first = self.make_dimension(None)
        second = self.make_dimension(None)

        first.evidence.append(self.make_evidence())

        self.assertEqual(second.evidence, [])


if __name__ == "__main__":

    unittest.main()
