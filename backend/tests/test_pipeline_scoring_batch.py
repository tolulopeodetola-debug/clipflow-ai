import unittest

from unittest.mock import (
    patch,
    Mock,
)

from app.services.pipeline_scoring_service import (
    PipelineScoringError,
    score_selected_candidates,
)

from app.services.scoring_engine import (
    ScoringExecutionError,
)

from app.services.scoring_input_service import (
    ScoringInputAssemblyError,
)


MODULE = (
    "app.services.pipeline_scoring_service"
)


class PipelineScoringBatchTests(unittest.TestCase):

    def setUp(self):

        self.candidates = [
            {"candidate_id": "candidate-1"},
            {"candidate_id": "candidate-2"},
            {"candidate_id": "candidate-3"},
        ]

        self.transcript = {
            "video_id": "video-test",
        }

        self.context = Mock()

        self.context.policy_id = "policy-test"

        self.context.policy_version = 1

        self.score = Mock()

        self.score.to_dict.return_value = {
            "policy_id": "policy-test",
            "policy_version": 1,
            "result": {
                "scoring_stage": "preliminary",
            },
        }

        self.context_patch = patch(
            f"{MODULE}.load_pipeline_scoring_context",
            return_value=self.context,
        )

        self.scorer_patch = patch(
            f"{MODULE}.score_pipeline_candidate",
            return_value=self.score,
        )

        self.loader = self.context_patch.start()

        self.scorer = self.scorer_patch.start()

        self.addCleanup(
            self.context_patch.stop
        )

        self.addCleanup(
            self.scorer_patch.stop
        )

    def run_batch(self, **overrides):

        arguments = {
            "video_id": "video-test",
            "candidates": self.candidates,
            "transcript_payload": self.transcript,
        }

        arguments.update(overrides)

        return score_selected_candidates(
            **arguments
        )

    def test_all_candidates_scored(self):

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "completed",
        )

        self.assertEqual(
            batch["summary"],
            {
                "requested": 3,
                "scored": 3,
                "failed": 0,
            },
        )

    def test_policy_loaded_once(self):

        self.run_batch()

        self.loader.assert_called_once_with(
            "video-test"
        )

    def test_each_candidate_scored_once(self):

        self.run_batch()

        self.assertEqual(
            self.scorer.call_count,
            3,
        )

        for call, candidate in zip(
            self.scorer.call_args_list,
            self.candidates,
        ):

            self.assertEqual(
                call.kwargs["candidate"],
                candidate,
            )

    def test_same_policy_context_used(self):

        self.run_batch()

        for call in self.scorer.call_args_list:

            self.assertIs(
                call.kwargs["context"],
                self.context,
            )

    def test_policy_identity_preserved(self):

        batch = self.run_batch()

        self.assertEqual(
            batch["policy_id"],
            "policy-test",
        )

        self.assertEqual(
            batch["policy_version"],
            1,
        )

    def test_empty_candidates_skipped(self):

        batch = self.run_batch(
            candidates=[]
        )

        self.assertEqual(
            batch["status"],
            "skipped",
        )

        self.loader.assert_not_called()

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

        self.assertEqual(
            batch["summary"]["failed"],
            1,
        )

        self.assertTrue(
            batch["failures"][0]["retryable"]
        )

        self.assertEqual(
            batch["failures"][0][
                "source_candidate_id"
            ],
            "candidate-2",
        )

    def test_all_provider_requests_fail(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Provider unavailable.",
                category="provider_retryable",
                retryable=True,
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "failed",
        )

        self.assertEqual(
            batch["summary"]["failed"],
            3,
        )

        self.assertEqual(
            batch["scores"],
            [],
        )

    def test_invalid_response_not_retryable(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Invalid response.",
                category="invalid_response",
                retryable=False,
            )
        )

        batch = self.run_batch()

        for failure in batch["failures"]:

            self.assertFalse(
                failure["retryable"]
            )

            self.assertEqual(
                failure["category"],
                "invalid_response",
            )

    def test_invalid_input_recorded(self):

        self.scorer.side_effect = (
            ScoringInputAssemblyError(
                "Invalid transcript."
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["summary"]["failed"],
            3,
        )

        for failure in batch["failures"]:

            self.assertEqual(
                failure["category"],
                "invalid_input",
            )

    def test_missing_policy_stops_requests(self):

        self.loader.side_effect = (
            PipelineScoringError(
                "Policy unavailable."
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["status"],
            "failed",
        )

        self.assertEqual(
            batch["summary"]["failed"],
            3,
        )

        self.scorer.assert_not_called()

    def test_error_message_sanitized(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Sensitive provider details.",
                category="provider_failure",
            )
        )

        batch = self.run_batch()

        self.assertNotIn(
            "Sensitive provider details",
            str(batch),
        )

    def test_client_forwarded(self):

        client = Mock()

        self.run_batch(
            client=client,
            model="test-model",
        )

        for call in self.scorer.call_args_list:

            self.assertIs(
                call.kwargs["client"],
                client,
            )

            self.assertEqual(
                call.kwargs["model"],
                "test-model",
            )

    def test_unexpected_errors_propagate(self):

        self.scorer.side_effect = (
            RuntimeError(
                "Unexpected programming error."
            )
        )

        with self.assertRaises(RuntimeError):

            self.run_batch()

    def test_no_fabricated_assessments(self):

        self.scorer.side_effect = (
            ScoringExecutionError(
                "Unavailable.",
                category="provider_failure",
            )
        )

        batch = self.run_batch()

        self.assertEqual(
            batch["scores"],
            [],
        )

        for failure in batch["failures"]:

            self.assertNotIn(
                "overall_score",
                failure,
            )

            self.assertNotIn(
                "eligibility_status",
                failure,
            )


if __name__ == "__main__":

    unittest.main()
