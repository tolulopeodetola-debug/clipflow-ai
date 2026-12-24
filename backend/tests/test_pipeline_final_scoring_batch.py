import copy
import unittest

from uuid import uuid4
from unittest.mock import Mock, patch

from app.services.pipeline_scoring_service import (
    score_rendered_clips,
    PipelineScoringError,
)

from app.services.scoring_engine import (
    ScoringExecutionError,
)

from app.services.scoring_input_service import (
    ScoringInputAssemblyError,
)


MODULE = "app.services.pipeline_scoring_service"


class FinalScoringBatchTests(unittest.TestCase):

    def setUp(self):

        self.clips = [
            {
                "candidate_id": f"candidate-{i}",
                "candidate": {
                    "candidate_id": f"candidate-{i}",
                },
                "clip_asset_id": str(uuid4()),
                "status": "passed",
                "assets": {
                    "clip_path": "test.mp4",
                },
                "quality_control": {
                    "status": "passed",
                },
            }
            for i in range(3)
        ]

        self.preliminary = {
            "policy_id": "original-policy",
            "policy_version": 2,
        }

        self.context = Mock()

        self.score = Mock()

        self.score.to_dict.return_value = {
            "result": {
                "scoring_stage": "final",
            },
        }

        loader_patch = patch(
            f"{MODULE}.load_attempt_scoring_context",
            return_value=self.context,
        )

        scorer_patch = patch(
            f"{MODULE}.score_pipeline_final_clip",
            return_value=self.score,
        )

        self.loader = loader_patch.start()

        self.scorer = scorer_patch.start()

        self.addCleanup(loader_patch.stop)

        self.addCleanup(scorer_patch.stop)

    def run_batch(self, **overrides):

        arguments = {
            "video_id": "video-test",
            "clips": self.clips,
            "transcript_payload": {
                "video_id": "video-test",
            },
            "preliminary_batch": self.preliminary,
        }

        arguments.update(overrides)

        return score_rendered_clips(
            **arguments
        )

    def test_all_reviewable_clips_scored(self):

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "completed",
        )

        self.assertEqual(
            batch["summary"]["scored"],
            3,
        )

    def test_original_policy_reused(self):

        self.run_batch()

        self.loader.assert_called_once_with(
            "video-test",
            "original-policy",
            2,
        )

    def test_same_context_for_every_clip(self):

        self.run_batch()

        for call in self.scorer.call_args_list:

            self.assertIs(
                call.kwargs["context"],
                self.context,
            )

    def test_reserved_asset_identity_forwarded(self):

        self.run_batch()

        for clip, call in zip(
            self.clips,
            self.scorer.call_args_list,
        ):

            self.assertEqual(
                call.kwargs["clip_asset_id"],
                clip["clip_asset_id"],
            )

    def test_quality_report_forwarded(self):

        self.run_batch()

        for clip, call in zip(
            self.clips,
            self.scorer.call_args_list,
        ):

            self.assertIs(
                call.kwargs["quality_report"],
                clip["quality_control"],
            )

    def test_failed_quality_skipped(self):

        self.clips[0]["status"] = "failed"

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["skipped"],
            1,
        )

        self.assertEqual(
            self.scorer.call_count,
            2,
        )

    def test_quality_warnings_scored(self):

        self.clips[0]["status"] = (
            "passed_with_warnings"
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["scored"],
            3,
        )

    def test_empty_batch_skipped(self):

        batch = self.run_batch(
            clips=[]
        )

        self.assertEqual(
            batch["status"],
            "skipped",
        )

        self.loader.assert_not_called()

        self.scorer.assert_not_called()

    def test_all_failed_clips_skipped(self):

        for clip in self.clips:

            clip["status"] = "failed"

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "skipped",
        )

        self.assertEqual(
            batch["summary"]["skipped"],
            3,
        )

        self.scorer.assert_not_called()

    def test_missing_policy_blocks_requests(self):

        batch = self.run_batch(
            preliminary_batch={}
        )

        self.assertEqual(
            batch["status"],
            "failed",
        )

        self.scorer.assert_not_called()

    def test_policy_version_mismatch(self):

        self.loader.side_effect = (
            PipelineScoringError(
                "Policy version mismatch."
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["failed"],
            3,
        )

        self.scorer.assert_not_called()

    def test_partial_provider_failure(self):

        self.scorer.side_effect = [
            self.score,
            ScoringExecutionError(
                "Provider unavailable.",
                category="provider_retryable",
                retryable=True,
            ),
            self.score,
        ]

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "partial",
        )

        self.assertEqual(
            batch["summary"]["scored"],
            2,
        )

        self.assertTrue(
            batch["failures"][0]["retryable"]
        )

        self.assertEqual(
            batch["failures"][0]["clip_asset_id"],
            self.clips[1]["clip_asset_id"],
        )

    def test_invalid_input_failure(self):

        self.scorer.side_effect = (
            ScoringInputAssemblyError(
                "Invalid quality report."
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["failed"],
            3,
        )

        self.assertEqual(
            batch["failures"][0]["category"],
            "invalid_input",
        )

    def test_missing_assets_rejected(self):

        self.clips[0]["assets"] = None

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["failed"],
            1,
        )

        self.assertEqual(
            self.scorer.call_count,
            2,
        )

    def test_error_details_sanitized(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Sensitive provider details.",
                category="provider_failure",
                retryable=False,
            )
        )

        batch = self.run_batch()

        self.assertNotIn(
            "Sensitive provider details",
            str(batch),
        )

    def test_original_clips_unchanged(self):

        original = copy.deepcopy(
            self.clips
        )

        self.run_batch()

        self.assertEqual(
            self.clips,
            original,
        )

    def test_no_fabricated_scores(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Unavailable.",
                category="provider_failure",
                retryable=False,
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["scores"],
            [],
        )

        for failure in batch["failures"]:

            self.assertNotIn(
                "eligibility_status",
                failure,
            )

    def test_unexpected_error_propagates(self):

        self.scorer.side_effect = RuntimeError(
            "Unexpected programming error."
        )

        with self.assertRaises(RuntimeError):

            self.run_batch()


if __name__ == "__main__":

    unittest.main()
