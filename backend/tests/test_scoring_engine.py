import json
import unittest

from unittest.mock import patch, Mock

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringInput,
    ScoringEvidence,
)

from app.services.scoring_config import (
    get_default_scoring_configuration,
)

from app.services.scoring_prompt import (
    SCORING_PROMPT_VERSION,
    build_evidence_catalog,
)

from app.services.scoring_ai_service import (
    RawScoringResponse,
    SCORING_ENGINE_VERSION,
    ScoringAIError,
    ScoringAIConfigurationError,
    ScoringAIRetryableError,
    ScoringAIResponseError,
)

from app.services.scoring_engine import (
    ScoringExecutionError,
    execute_scoring,
    score_preliminary,
    score_final,
)


REQUEST_PATH = (
    "app.services.scoring_engine."
    "request_ai_assessment"
)


class ScoringEngineTests(unittest.TestCase):

    def setUp(self):

        self.configuration = (
            get_default_scoring_configuration()
        )

        self.preliminary = ScoringInput(
            workspace_id="test-workspace",
            source_candidate_id="test-candidate",
            scoring_stage="preliminary",
            title="Synthetic gaming comeback",
            transcript=(
                "Watch this! We actually won!"
            ),
            start_seconds=10,
            end_seconds=55,
            niche="Gaming",
            evidence=[
                ScoringEvidence(
                    source="trend_data",
                    description="Synthetic trend data.",
                ),
                ScoringEvidence(
                    source="historical_analytics",
                    description="Synthetic analytics.",
                ),
                ScoringEvidence(
                    source="audience_profile",
                    description="Synthetic gaming audience.",
                ),
                ScoringEvidence(
                    source="duplicate_analysis",
                    description="Synthetic duplicate check.",
                ),
                ScoringEvidence(
                    source="transcript",
                    description="Opening seconds: Watch this!",
                    reference="opening:0-5",
                ),
            ],
        )

        self.final = self.make_final()

    def make_final(self, quality_status="passed"):

        data = self.preliminary.model_dump()

        data.update(
            scoring_stage="final",
            clip_asset_id="test-clip-asset",
            quality_status=quality_status,
        )

        return ScoringInput.model_validate(data)

    def make_response(
        self,
        scoring_input,
        *,
        missing=(),
        scores=None,
        confidence=85,
    ):

        scores = scores or {}

        catalog = build_evidence_catalog(
            scoring_input
        )

        references = {
            "engagement": 0,
            "virality": 0,
            "trending": 1,
            "views": 2,
            "retention": 0,
            "hook": 5,
            "audience_relevance": 3,
            "uniqueness": 4,
        }

        dimensions = {}

        for name in SCORING_DIMENSIONS:

            if name in missing:

                dimensions[name] = {
                    "score": None,
                    "confidence": None,
                    "reasoning": "Evidence unavailable.",
                    "evidence": [],
                }

            else:

                dimensions[name] = {
                    "score": scores.get(name, 90),
                    "confidence": confidence,
                    "reasoning": "Synthetic assessment.",
                    "evidence": [
                        dict(catalog[references[name]])
                    ],
                }

        return RawScoringResponse(
            content=json.dumps({
                "scoring_stage": (
                    scoring_input.scoring_stage.value
                ),
                "dimensions": dimensions,
                "reasoning": "Synthetic assessment.",
            }),
            requested_model="test-model",
            model_name="test-model-version",
            prompt_version=SCORING_PROMPT_VERSION,
            scoring_engine_version=SCORING_ENGINE_VERSION,
            response_id="test-response",
            input_tokens=100,
            output_tokens=200,
            total_tokens=300,
        )

    def run_scoring(
        self,
        scoring_input,
        **response_options,
    ):

        response = self.make_response(
            scoring_input,
            **response_options,
        )

        with patch(
            REQUEST_PATH,
            return_value=response,
        ):

            return execute_scoring(
                scoring_input,
                self.configuration,
            )

    def test_preliminary_complete_pending(self):

        result = self.run_scoring(self.preliminary)

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "pending",
        )

    def test_final_complete_eligible(self):

        result = self.run_scoring(self.final)

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "eligible",
        )

    def test_weighted_score(self):

        result = self.run_scoring(self.final)

        self.assertAlmostEqual(
            result.weighted_scores.overall_score,
            90,
        )

    def test_weighted_confidence(self):

        result = self.run_scoring(self.final)

        self.assertAlmostEqual(
            result.weighted_scores.confidence_score,
            85,
        )

    def test_missing_evidence_not_eligible(self):

        result = self.run_scoring(
            self.final,
            missing=("trending", "views"),
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "insufficient_evidence",
        )

        self.assertIsNone(
            result.evaluation.overall_score
        )

    def test_low_dimension_blocks(self):

        result = self.run_scoring(
            self.final,
            scores={"hook": 50},
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "blocked",
        )

    def test_low_confidence_blocks(self):

        result = self.run_scoring(
            self.final,
            confidence=60,
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "blocked",
        )

    def test_failed_quality_blocks(self):

        result = self.run_scoring(
            self.make_final("failed")
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "blocked",
        )

        self.assertIn(
            "quality_control_failed",
            result.evaluation.blockers,
        )

    def test_quality_warnings_allowed(self):

        result = self.run_scoring(
            self.make_final("passed_with_warnings")
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "eligible",
        )

    def test_preliminary_wrapper(self):

        with patch(
            REQUEST_PATH,
            return_value=self.make_response(
                self.preliminary
            ),
        ):

            result = score_preliminary(
                self.preliminary,
                self.configuration,
            )

        self.assertEqual(
            result.scoring_stage.value,
            "preliminary",
        )

    def test_final_wrapper(self):

        with patch(
            REQUEST_PATH,
            return_value=self.make_response(
                self.final
            ),
        ):

            result = score_final(
                self.final,
                self.configuration,
            )

        self.assertEqual(
            result.scoring_stage.value,
            "final",
        )

    def test_preliminary_rejects_final_input(self):

        with patch(REQUEST_PATH) as request:

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                score_preliminary(
                    self.final,
                    self.configuration,
                )

            request.assert_not_called()

        self.assertEqual(
            context.exception.category,
            "invalid_stage",
        )

    def test_final_rejects_preliminary_input(self):

        with patch(REQUEST_PATH) as request:

            with self.assertRaises(
                ScoringExecutionError
            ):

                score_final(
                    self.preliminary,
                    self.configuration,
                )

            request.assert_not_called()

    def test_execution_metadata(self):

        result = self.run_scoring(self.final)

        self.assertEqual(
            result.metadata.actual_model,
            "test-model-version",
        )

        self.assertEqual(
            result.metadata.response_id,
            "test-response",
        )

        self.assertEqual(
            result.metadata.total_tokens,
            300,
        )

        self.assertGreaterEqual(
            result.metadata.latency_seconds,
            0,
        )

    def test_execution_identity(self):

        result = self.run_scoring(self.final)

        self.assertEqual(
            result.workspace_id,
            "test-workspace",
        )

        self.assertEqual(
            result.source_candidate_id,
            "test-candidate",
        )

        self.assertEqual(
            result.clip_asset_id,
            "test-clip-asset",
        )

    def test_preliminary_asset_is_null(self):

        result = self.run_scoring(self.preliminary)

        self.assertIsNone(result.clip_asset_id)

    def test_serializable_result(self):

        result = self.run_scoring(self.final)

        serialized = json.dumps(
            result.to_dict(),
            allow_nan=False,
        )

        self.assertIsInstance(serialized, str)

    def test_raw_response_not_exposed(self):

        result = self.run_scoring(self.final)

        self.assertNotIn(
            "raw_response",
            result.to_dict(),
        )

        self.assertNotIn(
            "content",
            result.to_dict(),
        )

    def test_configuration_snapshot(self):

        result = self.run_scoring(self.final)

        self.assertEqual(
            result.configuration.to_dict(),
            self.configuration.to_dict(),
        )

        self.assertIsNot(
            result.configuration.weights,
            self.configuration.weights,
        )

    def test_input_not_mutated(self):

        before = self.final.model_dump()

        self.run_scoring(self.final)

        self.assertEqual(
            self.final.model_dump(),
            before,
        )

    def test_configuration_not_mutated(self):

        before = self.configuration.to_dict()

        self.run_scoring(self.final)

        self.assertEqual(
            self.configuration.to_dict(),
            before,
        )

    def test_client_and_model_forwarded(self):

        client = Mock()

        with patch(
            REQUEST_PATH,
            return_value=self.make_response(
                self.final
            ),
        ) as request:

            execute_scoring(
                self.final,
                self.configuration,
                client=client,
                model="custom-model",
            )

        self.assertIs(
            request.call_args.kwargs["client"],
            client,
        )

        self.assertEqual(
            request.call_args.kwargs["model"],
            "custom-model",
        )

    def test_configuration_failure(self):

        with patch(
            REQUEST_PATH,
            side_effect=ScoringAIConfigurationError(
                "Sensitive provider error"
            ),
        ):

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                execute_scoring(
                    self.final,
                    self.configuration,
                )

        self.assertEqual(
            context.exception.category,
            "configuration",
        )

        self.assertFalse(
            context.exception.retryable
        )

        self.assertNotIn(
            "Sensitive",
            str(context.exception),
        )

    def test_retryable_failure(self):

        with patch(
            REQUEST_PATH,
            side_effect=ScoringAIRetryableError(
                "Temporary failure"
            ),
        ) as request:

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                execute_scoring(
                    self.final,
                    self.configuration,
                )

        self.assertTrue(
            context.exception.retryable
        )

        self.assertEqual(
            context.exception.category,
            "provider_retryable",
        )

        request.assert_called_once()

    def test_invalid_response_failure(self):

        with patch(
            REQUEST_PATH,
            side_effect=ScoringAIResponseError(
                "Invalid response"
            ),
        ):

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                execute_scoring(
                    self.final,
                    self.configuration,
                )

        self.assertEqual(
            context.exception.category,
            "invalid_response",
        )

        self.assertFalse(
            context.exception.retryable
        )

    def test_permanent_provider_failure(self):

        with patch(
            REQUEST_PATH,
            side_effect=ScoringAIError(
                "Provider failure"
            ),
        ):

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                execute_scoring(
                    self.final,
                    self.configuration,
                )

        self.assertEqual(
            context.exception.category,
            "provider_failure",
        )

    def test_malformed_json_fails_closed(self):

        from dataclasses import replace

        response = replace(
            self.make_response(self.final),
            content="invalid JSON",
        )

        with patch(
            REQUEST_PATH,
            return_value=response,
        ):

            with self.assertRaises(
                ScoringExecutionError
            ) as context:

                execute_scoring(
                    self.final,
                    self.configuration,
                )

        self.assertEqual(
            context.exception.category,
            "invalid_response",
        )

    def test_preliminary_never_eligible(self):

        result = self.run_scoring(
            self.preliminary,
            scores={
                name: 100
                for name in SCORING_DIMENSIONS
            },
            confidence=100,
        )

        self.assertEqual(
            result.evaluation.eligibility_status.value,
            "pending",
        )

    def test_unexpected_error_not_silently_swallowed(self):

        with patch(
            REQUEST_PATH,
            side_effect=RuntimeError(
                "Unexpected programming error"
            ),
        ):

            with self.assertRaises(RuntimeError):

                execute_scoring(
                    self.final,
                    self.configuration,
                )


if __name__ == "__main__":

    unittest.main()
