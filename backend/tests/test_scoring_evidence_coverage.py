import json
import unittest

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringInput,
)

from app.services.scoring_config import (
    get_default_scoring_configuration,
)

from app.services.scoring_ai_service import (
    RawScoringResponse,
    SCORING_ENGINE_VERSION,
)

from app.services.scoring_prompt import (
    SCORING_PROMPT_VERSION,
    build_evidence_catalog,
    build_scoring_messages,
)

from app.services.scoring_response_validator import (
    has_required_evidence,
    validate_ai_response,
)

from app.services.scoring_calculator import (
    calculate_weighted_scores,
)

from app.services.scoring_evaluator import (
    evaluate_scoring,
)


CONTENT_DIMENSIONS = (
    "engagement",
    "virality",
    "retention",
    "hook",
)


class ScoringEvidenceCoverageTests(
    unittest.TestCase
):

    def setUp(self):

        self.configuration = (
            get_default_scoring_configuration()
        )

        self.external = [
            {
                "source": source,
                "description": (
                    f"Synthetic {source} test fixture."
                ),
                "reference": f"test:{source}:1",
            }
            for source in (
                "trend_data",
                "historical_analytics",
                "audience_profile",
                "duplicate_analysis",
            )
        ]

        self.technical = [
            {
                "source": "visual_analysis",
                "description": "No black frames.",
                "reference": "rendered:visual_analysis",
            },
            {
                "source": "audio_analysis",
                "description": "No extended silence.",
                "reference": "rendered:audio_analysis",
            },
            {
                "source": "quality_control",
                "description": "All technical checks passed.",
                "reference": "rendered:quality_control",
            },
        ]

        self.timing = {
            "source": "transcript",
            "description": (
                "Estimated speech coverage is 95 percent."
            ),
            "reference": "transcript_timing:0-45",
        }

        self.opening = {
            "source": "transcript",
            "description": (
                "Opening spoken words: "
                "Nobody expected what happened next."
            ),
            "reference": "opening:0-5",
        }

    def make_input(
        self,
        *,
        stage="final",
        transcript="",
        evidence=None,
        quality_status="passed",
    ):

        values = {
            "workspace_id": "test-workspace",
            "source_candidate_id": "test-candidate",
            "scoring_stage": stage,
            "title": "Synthetic test candidate",
            "hook": "Generated suggested hook",
            "start_seconds": 0.0,
            "end_seconds": 45.0,
            "transcript": transcript,
            "evidence": evidence or [],
        }

        if stage == "final":

            values.update({
                "clip_asset_id": "test-asset",
                "quality_status": quality_status,
            })

        return ScoringInput(**values)

    def complete_input(self, **overrides):

        values = {
            "transcript": (
                "Nobody expected what happened next. "
                "The entire situation changed."
            ),
            "evidence": [
                self.opening,
                *self.external,
            ],
        }

        values.update(overrides)

        return self.make_input(**values)

    def assess(
        self,
        scoring_input,
        *,
        score=90,
        confidence=85,
        force_reference=None,
        score_overrides=None,
    ):

        catalog = build_evidence_catalog(
            scoring_input
        )

        source_map = {
            "trending": "trend_data",
            "views": "historical_analytics",
            "audience_relevance": "audience_profile",
            "uniqueness": "duplicate_analysis",
        }

        dimensions = {}

        for name in SCORING_DIMENSIONS:

            if force_reference is not None:

                selected = [
                    item
                    for item in catalog
                    if item["reference"] == force_reference
                ]

            elif name == "hook":

                selected = [
                    item
                    for item in catalog
                    if item["reference"].startswith(
                        "opening:"
                    )
                ]

            elif name in CONTENT_DIMENSIONS:

                selected = [
                    item
                    for item in catalog
                    if item["source"] == "transcript"
                ]

            else:

                selected = [
                    item
                    for item in catalog
                    if item["source"] == source_map[name]
                ]

            dimension_score = (
                score_overrides or {}
            ).get(name, score)

            dimensions[name] = {
                "score": (
                    dimension_score
                    if selected
                    else None
                ),
                "confidence": (
                    confidence
                    if selected
                    else None
                ),
                "reasoning": "Synthetic test assessment.",
                "evidence": selected[:1],
            }

        payload = {
            "scoring_stage": (
                scoring_input.scoring_stage.value
            ),
            "dimensions": dimensions,
            "reasoning": "Synthetic test assessment.",
        }

        response = RawScoringResponse(
            content=json.dumps(payload),
            requested_model="test-model",
            model_name="test-model",
            prompt_version=SCORING_PROMPT_VERSION,
            scoring_engine_version=(
                SCORING_ENGINE_VERSION
            ),
            response_id="test-response",
            input_tokens=100,
            output_tokens=100,
            total_tokens=200,
        )

        return validate_ai_response(
            scoring_input,
            response,
        )

    def evaluate(self, scoring_input, **kwargs):

        assessment = self.assess(
            scoring_input,
            **kwargs,
        )

        weighted = calculate_weighted_scores(
            assessment,
            self.configuration,
        )

        evaluation = evaluate_scoring(
            scoring_input,
            assessment,
            self.configuration,
        )

        return assessment, weighted, evaluation

    def test_visual_quality_not_content(self):

        evidence = [{
            "source": "visual_analysis",
            "description": "No black frames.",
            "reference": "evidence:1",
        }]

        for name in CONTENT_DIMENSIONS:

            with self.subTest(name=name):

                self.assertFalse(
                    has_required_evidence(
                        name,
                        evidence,
                    )
                )

    def test_audio_quality_not_content(self):

        evidence = [{
            "source": "audio_analysis",
            "description": "No extended silence.",
            "reference": "evidence:1",
        }]

        for name in CONTENT_DIMENSIONS:

            self.assertFalse(
                has_required_evidence(
                    name,
                    evidence,
                )
            )

    def test_timing_statistics_not_content(self):

        scoring_input = self.make_input(
            evidence=[self.timing]
        )

        assessment = self.assess(
            scoring_input,
            force_reference="evidence:1",
        )

        for name in CONTENT_DIMENSIONS:

            self.assertIsNone(
                assessment.dimensions[name].score
            )

    def test_technical_only_high_scores_removed(self):

        scoring_input = self.make_input(
            evidence=self.technical
        )

        assessment, weighted, evaluation = (
            self.evaluate(
                scoring_input,
                score=99,
                confidence=99,
                force_reference="evidence:1",
            )
        )

        self.assertEqual(
            len(assessment.missing_dimensions),
            8,
        )

        self.assertEqual(
            weighted.evidence_coverage,
            0,
        )

        self.assertIsNone(
            weighted.overall_score
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "insufficient_evidence",
        )

    def test_generated_hook_not_opening(self):

        scoring_input = self.make_input()

        assessment = self.assess(scoring_input)

        self.assertIsNone(
            assessment.dimensions["hook"].score
        )

    def test_general_transcript_not_opening(self):

        scoring_input = self.make_input(
            transcript="General spoken content."
        )

        assessment = self.assess(
            scoring_input,
            force_reference="transcript:1",
        )

        self.assertIsNone(
            assessment.dimensions["hook"].score
        )

    def test_technical_opening_not_content(self):

        scoring_input = self.make_input(
            evidence=[{
                "source": "visual_analysis",
                "description": "No black opening frames.",
                "reference": "opening:0-5",
            }]
        )

        assessment = self.assess(
            scoring_input,
            force_reference="opening:1",
        )

        self.assertIsNone(
            assessment.dimensions["hook"].score
        )

    def test_spoken_content_preserved(self):

        scoring_input = self.make_input(
            transcript="Actual spoken content."
        )

        assessment = self.assess(scoring_input)

        for name in (
            "engagement",
            "virality",
            "retention",
        ):

            self.assertEqual(
                assessment.dimensions[name].score,
                90,
            )

    def test_spoken_opening_preserved(self):

        scoring_input = self.make_input(
            evidence=[self.opening]
        )

        assessment = self.assess(scoring_input)

        self.assertEqual(
            assessment.dimensions["hook"].score,
            90,
        )

    def test_technical_evidence_can_supplement(self):

        evidence = [
            {
                "source": "visual_analysis",
                "description": "No black frames.",
                "reference": "evidence:1",
            },
            {
                "source": "transcript",
                "description": "Actual spoken words.",
                "reference": "transcript:1",
            },
        ]

        self.assertTrue(
            has_required_evidence(
                "engagement",
                evidence,
            )
        )

    def test_cold_start_coverage(self):

        scoring_input = self.make_input(
            transcript="Actual spoken content.",
            evidence=[self.opening],
        )

        assessment, weighted, evaluation = (
            self.evaluate(scoring_input)
        )

        self.assertAlmostEqual(
            weighted.evidence_coverage,
            60.0,
        )

        self.assertEqual(
            set(assessment.missing_dimensions),
            {
                "trending",
                "views",
                "audience_relevance",
                "uniqueness",
            },
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "insufficient_evidence",
        )

    def test_missing_evidence_no_aggregate(self):

        scoring_input = self.make_input(
            transcript="Actual spoken content.",
            evidence=[self.opening],
        )

        _, weighted, _ = self.evaluate(
            scoring_input,
            score=100,
            confidence=100,
        )

        self.assertIsNone(
            weighted.overall_score
        )

        self.assertIsNone(
            weighted.confidence_score
        )

    def test_complete_coverage(self):

        _, weighted, _ = self.evaluate(
            self.complete_input()
        )

        self.assertAlmostEqual(
            weighted.evidence_coverage,
            100.0,
        )

        self.assertAlmostEqual(
            weighted.overall_score,
            90.0,
        )

        self.assertAlmostEqual(
            weighted.confidence_score,
            85.0,
        )

    def test_complete_final_eligible(self):

        _, _, evaluation = self.evaluate(
            self.complete_input()
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "eligible",
        )

    def test_preliminary_remains_pending(self):

        _, _, evaluation = self.evaluate(
            self.complete_input(
                stage="preliminary"
            )
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "pending",
        )

    def test_low_confidence_blocks(self):

        _, _, evaluation = self.evaluate(
            self.complete_input(),
            confidence=60,
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "blocked",
        )

        self.assertIn(
            "confidence_below_threshold",
            evaluation.blockers,
        )

    def test_fractional_confidence_not_inflated(self):

        _, weighted, evaluation = self.evaluate(
            self.complete_input(),
            confidence=0.85,
        )

        self.assertAlmostEqual(
            weighted.confidence_score,
            0.85,
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "blocked",
        )

    def test_failed_quality_blocks(self):

        _, _, evaluation = self.evaluate(
            self.complete_input(
                quality_status="failed"
            )
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "blocked",
        )

        self.assertIn(
            "quality_control_failed",
            evaluation.blockers,
        )

    def test_quality_warning_preserved(self):

        _, _, evaluation = self.evaluate(
            self.complete_input(
                quality_status="passed_with_warnings"
            )
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "eligible",
        )

    def test_low_hook_blocks_high_overall(self):

        _, weighted, evaluation = self.evaluate(
            self.complete_input(),
            score_overrides={"hook": 50},
        )

        self.assertGreater(
            weighted.overall_score,
            80,
        )

        self.assertIn(
            "dimension_below_threshold:hook",
            evaluation.blockers,
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "blocked",
        )

    def test_failed_quality_precedes_missing_evidence(self):

        _, _, evaluation = self.evaluate(
            self.make_input(
                quality_status="failed"
            )
        )

        self.assertEqual(
            evaluation.eligibility_status.value,
            "blocked",
        )

    def test_prompt_version(self):

        self.assertEqual(
            SCORING_PROMPT_VERSION,
            "1.2",
        )

    def test_prompt_contains_content_requirements(self):

        messages = build_scoring_messages(
            self.complete_input()
        )

        self.assertIn(
            "CONTENT EVIDENCE REQUIREMENTS",
            messages[0]["content"],
        )

    def test_prompt_confidence_not_probability(self):

        messages = build_scoring_messages(
            self.complete_input()
        )

        self.assertIn(
            "not a calibrated probability",
            messages[0]["content"],
        )


if __name__ == "__main__":

    unittest.main()
