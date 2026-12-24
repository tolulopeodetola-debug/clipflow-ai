import json
import unittest

from dataclasses import replace

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringInput,
    ScoringEvidence,
)

from app.services.scoring_prompt import (
    SCORING_PROMPT_VERSION,
    build_evidence_catalog,
    build_output_example,
)

from app.services.scoring_ai_service import (
    RawScoringResponse,
    ScoringAIResponseError,
    SCORING_ENGINE_VERSION,
)

from app.services.scoring_response_validator import (
    parse_response_json,
    validate_ai_response,
)


class ScoringResponseValidatorTests(unittest.TestCase):

    def setUp(self):

        self.scoring_input = ScoringInput(
            workspace_id="test-workspace",
            source_candidate_id="test-candidate",
            scoring_stage="preliminary",
            title="Synthetic gaming clip",
            transcript="An unexpected gaming comeback.",
            start_seconds=10,
            end_seconds=55,
            evidence=[
                ScoringEvidence(
                    source="trend_data",
                    description="Synthetic current trend data.",
                ),
                ScoringEvidence(
                    source="historical_analytics",
                    description="Synthetic historical analytics.",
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

        self.catalog = build_evidence_catalog(
            self.scoring_input
        )

        self.payload = build_output_example(
            self.scoring_input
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

        for name in SCORING_DIMENSIONS:

            self.payload["dimensions"][name] = {
                "score": 90,
                "confidence": 85,
                "reasoning": "Synthetic assessment.",
                "evidence": [
                    dict(self.catalog[references[name]])
                ],
            }

    def response(self):

        return RawScoringResponse(
            content=json.dumps(self.payload),
            requested_model="test-model",
            model_name="test-model-version",
            prompt_version=SCORING_PROMPT_VERSION,
            scoring_engine_version=SCORING_ENGINE_VERSION,
        )

    def validate(self):

        return validate_ai_response(
            self.scoring_input,
            self.response(),
        )

    def dimension(self, name):

        return self.payload["dimensions"][name]

    def test_valid_complete_assessment(self):

        result = self.validate()

        self.assertTrue(result.has_complete_scores)

    def test_all_dimensions_preserved(self):

        self.assertEqual(
            set(self.validate().dimensions),
            set(SCORING_DIMENSIONS),
        )

    def test_trusted_model_metadata(self):

        self.assertEqual(
            self.validate().model_name,
            "test-model-version",
        )

    def test_invalid_json(self):

        with self.assertRaises(ScoringAIResponseError):

            parse_response_json("not JSON")

    def test_empty_json(self):

        with self.assertRaises(ScoringAIResponseError):

            parse_response_json("")

    def test_array_rejected(self):

        with self.assertRaises(ScoringAIResponseError):

            parse_response_json("[]")

    def test_duplicate_json_keys(self):

        with self.assertRaises(ScoringAIResponseError):

            parse_response_json('{"a": 1, "a": 2}')

    def test_nested_duplicate_keys(self):

        with self.assertRaises(ScoringAIResponseError):

            parse_response_json(
                '{"a": {"score": 1, "score": 2}}'
            )

    def test_nonfinite_json(self):

        for value in ["NaN", "Infinity", "-Infinity"]:

            with self.subTest(value=value):

                with self.assertRaises(
                    ScoringAIResponseError
                ):

                    parse_response_json(
                        '{"score": ' + value + '}'
                    )

    def test_missing_dimension(self):

        del self.payload["dimensions"]["hook"]

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_unknown_dimension(self):

        self.payload["dimensions"]["other"] = {}

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_missing_score_field(self):

        del self.dimension("hook")["score"]

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_invalid_score_range(self):

        for value in [-1, 101]:

            with self.subTest(value=value):

                self.dimension("engagement")["score"] = value

                with self.assertRaises(
                    ScoringAIResponseError
                ):

                    self.validate()

    def test_boolean_score_rejected(self):

        self.dimension("engagement")["score"] = True

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_string_score_rejected(self):

        self.dimension("engagement")["score"] = "90"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_invalid_confidence(self):

        self.dimension("engagement")["confidence"] = 101

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_fractional_confidence_not_inflated(self):

        self.dimension("engagement")["confidence"] = 0.8

        result = self.validate()

        self.assertEqual(
            result.dimensions["engagement"].confidence,
            0.8,
        )

    def test_missing_confidence_rejected(self):

        self.dimension("engagement")["confidence"] = None

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_null_score_with_confidence_rejected(self):

        self.dimension("engagement")["score"] = None

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_scored_dimension_without_evidence(self):

        self.dimension("engagement")["evidence"] = []

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_unknown_evidence_reference(self):

        self.dimension("engagement")["evidence"][0][
            "reference"
        ] = "invented:1"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_evidence_source_mismatch(self):

        self.dimension("engagement")["evidence"][0][
            "source"
        ] = "trend_data"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_duplicate_evidence_reference(self):

        items = self.dimension("engagement")["evidence"]

        items.append(dict(items[0]))

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_original_evidence_restored(self):

        self.dimension("engagement")["evidence"][0][
            "description"
        ] = "Model-generated replacement."

        result = self.validate()

        self.assertEqual(
            result.dimensions["engagement"]
            .evidence[0].description,
            self.catalog[0]["description"],
        )

    def test_invalid_evidence_description(self):

        self.dimension("engagement")["evidence"][0][
            "description"
        ] = 123

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_unsupported_trending_removed(self):

        self.dimension("trending")["evidence"] = [
            dict(self.catalog[0])
        ]

        result = self.validate()

        self.assertIsNone(
            result.dimensions["trending"].score
        )

        self.assertIsNone(
            result.dimensions["trending"].confidence
        )

    def test_unsupported_views_removed(self):

        self.dimension("views")["evidence"] = [
            dict(self.catalog[0])
        ]

        self.assertIsNone(
            self.validate().dimensions["views"].score
        )

    def test_unsupported_audience_removed(self):

        self.dimension("audience_relevance")["evidence"] = [
            dict(self.catalog[0])
        ]

        self.assertIsNone(
            self.validate()
            .dimensions["audience_relevance"].score
        )

    def test_unsupported_uniqueness_removed(self):

        self.dimension("uniqueness")["evidence"] = [
            dict(self.catalog[0])
        ]

        self.assertIsNone(
            self.validate().dimensions["uniqueness"].score
        )

    def test_unsupported_hook_removed(self):

        self.dimension("hook")["evidence"] = [
            dict(self.catalog[0])
        ]

        result = self.validate()

        self.assertIsNone(
            result.dimensions["hook"].score
        )

        self.assertEqual(
            result.dimensions["hook"].evidence,
            [],
        )

    def test_supported_hook_preserved(self):

        self.assertEqual(
            self.validate().dimensions["hook"].score,
            90,
        )

    def test_unsupported_engagement_removed(self):

        self.dimension("engagement")["evidence"] = [
            dict(self.catalog[1])
        ]

        self.assertIsNone(
            self.validate().dimensions["engagement"].score
        )

    def test_unsupported_virality_removed(self):

        self.dimension("virality")["evidence"] = [
            dict(self.catalog[1])
        ]

        self.assertIsNone(
            self.validate().dimensions["virality"].score
        )

    def test_unsupported_retention_removed(self):

        self.dimension("retention")["evidence"] = [
            dict(self.catalog[1])
        ]

        self.assertIsNone(
            self.validate().dimensions["retention"].score
        )

    def test_valid_null_score(self):

        self.dimension("trending").update(
            score=None,
            confidence=None,
            evidence=[],
        )

        self.assertIn(
            "trending",
            self.validate().missing_dimensions,
        )

    def test_stage_mismatch(self):

        self.payload["scoring_stage"] = "final"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_unauthorized_eligibility_field(self):

        self.payload["eligibility_status"] = "eligible"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_unauthorized_overall_score(self):

        self.payload["overall_score"] = 100

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_model_metadata_injection(self):

        self.payload["model_name"] = "invented-model"

        with self.assertRaises(ScoringAIResponseError):

            self.validate()

    def test_prompt_version_mismatch(self):

        response = replace(
            self.response(),
            prompt_version="old-version",
        )

        with self.assertRaises(ScoringAIResponseError):

            validate_ai_response(
                self.scoring_input,
                response,
            )

    def test_engine_version_mismatch(self):

        response = replace(
            self.response(),
            scoring_engine_version="old-version",
        )

        with self.assertRaises(ScoringAIResponseError):

            validate_ai_response(
                self.scoring_input,
                response,
            )

    def test_long_transcript_catalog(self):

        data = self.scoring_input.model_dump()

        data["transcript"] = "x" * 10000

        scoring_input = ScoringInput.model_validate(data)

        catalog = build_evidence_catalog(scoring_input)

        transcript_items = [
            item
            for item in catalog
            if item["reference"].startswith("transcript:")
        ]

        self.assertEqual(len(transcript_items), 3)

        self.assertTrue(
            all(
                len(item["description"]) <= 4000
                for item in transcript_items
            )
        )

        self.assertEqual(
            sum(
                len(item["description"])
                for item in transcript_items
            ),
            10000,
        )

    def test_opening_reference_requires_content_source(self):

        data = self.scoring_input.model_dump()

        data["evidence"] = [
            {
                "source": "trend_data",
                "description": "Synthetic trend data.",
                "reference": "opening:0-5",
            }
        ]

        scoring_input = ScoringInput.model_validate(data)

        catalog = build_evidence_catalog(scoring_input)

        self.assertEqual(
            catalog[-1]["reference"],
            "evidence:1",
        )

    def test_input_not_mutated(self):

        original = self.scoring_input.model_dump()

        self.validate()

        self.assertEqual(
            self.scoring_input.model_dump(),
            original,
        )

    def test_deterministic_validation(self):

        self.assertEqual(
            self.validate().model_dump(),
            self.validate().model_dump(),
        )


if __name__ == "__main__":

    unittest.main()
