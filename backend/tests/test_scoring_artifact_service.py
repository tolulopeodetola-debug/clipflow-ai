import copy
import json
import unittest

from app.services.scoring_artifact_service import (
    ScoringArtifactError,
    deserialize_metadata,
    deserialize_pipeline_score,
)

import test_pipeline_final_scoring as final_tests
import test_pipeline_scoring_service as preliminary_tests


class ScoringArtifactTests(unittest.TestCase):

    def setUp(self):

        fixture = final_tests.PipelineFinalScoringTests()

        fixture.setUp()

        self.final = fixture.run_adapter()

        self.payload = json.loads(
            json.dumps(
                self.final.to_dict(),
                allow_nan=False,
            )
        )

    def test_final_round_trip(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            restored.to_dict(),
            self.payload,
        )

    def test_preliminary_round_trip(self):

        fixture = preliminary_tests.PipelineScoringTests()

        fixture.setUp()

        try:

            scored = fixture.run_adapter()

            payload = json.loads(
                json.dumps(
                    scored.to_dict(),
                    allow_nan=False,
                )
            )

            restored = deserialize_pipeline_score(
                payload
            )

            self.assertEqual(
                restored.to_dict(),
                payload,
            )

        finally:

            fixture.doCleanups()

    def test_policy_preserved(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            restored.policy_id,
            self.final.policy_id,
        )

        self.assertEqual(
            restored.policy_version,
            self.final.policy_version,
        )

    def test_missing_scores_preserved(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertIsNone(
            restored.result.weighted_scores.overall_score
        )

        self.assertIsNone(
            restored.result.weighted_scores.confidence_score
        )

    def test_eligibility_preserved(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            restored.result.evaluation.eligibility_status,
            self.final.result.evaluation.eligibility_status,
        )

    def test_metadata_preserved(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            restored.result.metadata,
            self.final.result.metadata,
        )

    def test_evidence_preserved(self):

        restored = deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            restored.scoring_input.evidence,
            self.final.scoring_input.evidence,
        )

        self.assertEqual(
            restored.result.assessment.dimensions,
            self.final.result.assessment.dimensions,
        )

    def test_missing_policy_rejected(self):

        self.payload.pop("policy_id")

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_empty_policy_rejected(self):

        self.payload["policy_id"] = ""

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_boolean_policy_version_rejected(self):

        self.payload["policy_version"] = True

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_invalid_policy_version_rejected(self):

        self.payload["policy_version"] = 0

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_unknown_artifact_field_rejected(self):

        self.payload["unexpected"] = True

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_missing_result_field_rejected(self):

        self.payload["result"].pop(
            "configuration"
        )

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_workspace_mismatch_rejected(self):

        self.payload["result"]["workspace_id"] = (
            "wrong-workspace"
        )

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_candidate_mismatch_rejected(self):

        self.payload["result"][
            "source_candidate_id"
        ] = "wrong-candidate"

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_asset_mismatch_rejected(self):

        self.payload["result"][
            "clip_asset_id"
        ] = "wrong-asset"

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_stage_mismatch_rejected(self):

        self.payload["result"][
            "scoring_stage"
        ] = "preliminary"

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_assessment_stage_mismatch_rejected(self):

        self.payload["result"]["assessment"][
            "scoring_stage"
        ] = "preliminary"

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_invalid_configuration_rejected(self):

        self.payload["result"]["configuration"][
            "minimum_overall_score"
        ] = 101

        with self.assertRaises(ScoringArtifactError):

            deserialize_pipeline_score(
                self.payload
            )

    def test_negative_token_count_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata["input_tokens"] = -1

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_boolean_token_count_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata["output_tokens"] = True

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_nonfinite_latency_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata["latency_seconds"] = float("nan")

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_negative_latency_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata["latency_seconds"] = -1

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_missing_metadata_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata.pop("prompt_version")

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_empty_model_rejected(self):

        metadata = self.payload["result"]["metadata"]

        metadata["actual_model"] = ""

        with self.assertRaises(ScoringArtifactError):

            deserialize_metadata(metadata)

    def test_original_artifact_unchanged(self):

        original = copy.deepcopy(
            self.payload
        )

        deserialize_pipeline_score(
            self.payload
        )

        self.assertEqual(
            self.payload,
            original,
        )


if __name__ == "__main__":

    unittest.main()
