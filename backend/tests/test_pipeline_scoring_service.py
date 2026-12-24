import json
import unittest

from dataclasses import replace
from unittest.mock import patch

from app.services.scoring_config import (
    get_default_scoring_configuration,
)

from app.services.pipeline_scoring_service import (
    PipelineScoringContext,
    PipelineScoringError,
    get_candidate_interval,
    score_pipeline_candidate,
)

from app.services.scoring_input_service import (
    ScoringInputAssemblyError,
)

import test_scoring_engine as engine_tests


REQUEST_PATH = (
    "app.services.scoring_engine."
    "request_ai_assessment"
)


class PipelineScoringTests(unittest.TestCase):

    def setUp(self):

        self.context = PipelineScoringContext(
            workspace_id="workspace-test",
            video_id="video-test",
            policy_id="policy-test",
            policy_version=1,
            configuration=(
                get_default_scoring_configuration()
            ),
        )

        self.candidate = {
            "candidate_id": "video-test_1",
            "title": "Synthetic comeback",
            "start": 10,
            "end": 55,
            "hook": "Watch this!",
            "summary": "A surprising comeback.",
            "engagement_score": 95,
        }

        self.transcript = {
            "video_id": "video-test",
            "duration": 100,
            "words": [
                {
                    "start": 10,
                    "end": 11,
                    "text": "Watch",
                },
                {
                    "start": 11,
                    "end": 12,
                    "text": "this!",
                },
                {
                    "start": 25,
                    "end": 26,
                    "text": "Amazing",
                },
                {
                    "start": 60,
                    "end": 61,
                    "text": "Outside",
                },
            ],
        }

        self.fixture = (
            engine_tests.ScoringEngineTests()
        )

        self.fixture.setUp()

    def run_adapter(self, **overrides):

        arguments = {
            "context": self.context,
            "candidate": self.candidate,
            "transcript_payload": self.transcript,
        }

        arguments.update(overrides)

        with patch(
            "app.services.pipeline_scoring_service."
            "score_preliminary"
        ) as scorer:

            def execute(
                scoring_input,
                configuration,
                **kwargs,
            ):

                self.fixture.configuration = (
                    configuration
                )

                response = self.fixture.make_response(
                    scoring_input,
                    missing=(
                        "trending",
                        "views",
                        "audience_relevance",
                        "uniqueness",
                        "hook",
                    ),
                )

                # The engine fixture uses catalog position
                # zero for engagement, virality and retention.
                # That is the actual transcript record.

                from app.services.scoring_engine import (
                    execute_scoring,
                )

                with patch(
                    REQUEST_PATH,
                    return_value=response,
                ):

                    return execute_scoring(
                        scoring_input,
                        configuration,
                    )

            scorer.side_effect = execute

            return score_pipeline_candidate(
                **arguments
            )

    def test_candidate_interval(self):

        self.assertEqual(
            get_candidate_interval(self.candidate),
            (10, 55),
        )

    def test_seconds_format(self):

        self.assertEqual(
            get_candidate_interval({
                "start_seconds": 10,
                "end_seconds": 55,
            }),
            (10, 55),
        )

    def test_conflicting_start_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            get_candidate_interval({
                "start": 10,
                "start_seconds": 20,
                "end": 55,
            })

    def test_conflicting_end_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            get_candidate_interval({
                "start": 10,
                "end": 55,
                "end_seconds": 60,
            })

    def test_missing_interval_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            get_candidate_interval({
                "start": 10,
            })

    def test_invalid_candidate_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            get_candidate_interval(None)

    def test_missing_candidate_id_rejected(self):

        candidate = dict(self.candidate)

        candidate.pop("candidate_id")

        with self.assertRaises(
            PipelineScoringError
        ):

            self.run_adapter(
                candidate=candidate
            )

    def test_preliminary_stage(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.result.scoring_stage.value,
            "preliminary",
        )

        self.assertIsNone(
            scored.scoring_input.clip_asset_id
        )

    def test_workspace_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.workspace_id,
            self.context.workspace_id,
        )

    def test_policy_identity_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.policy_id,
            self.context.policy_id,
        )

        self.assertEqual(
            scored.policy_version,
            self.context.policy_version,
        )

    def test_historical_policy_version(self):

        context = replace(
            self.context,
            policy_version=3,
        )

        scored = self.run_adapter(
            context=context
        )

        self.assertEqual(
            scored.policy_version, 3
        )

    def test_candidate_identity_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.source_candidate_id,
            self.candidate["candidate_id"],
        )

    def test_transcript_boundary(self):

        scored = self.run_adapter()

        self.assertIn(
            "Watch",
            scored.scoring_input.transcript,
        )

        self.assertNotIn(
            "Outside",
            scored.scoring_input.transcript,
        )

    def test_wrong_source_video_rejected(self):

        transcript = dict(self.transcript)

        transcript["video_id"] = "wrong-video"

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.run_adapter(
                transcript_payload=transcript
            )

    def test_cold_start_not_eligible(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.result.evaluation
            .eligibility_status.value,
            "insufficient_evidence",
        )

        self.assertIsNone(
            scored.result.weighted_scores
            .overall_score
        )

    def test_legacy_score_unchanged(self):

        self.run_adapter()

        self.assertEqual(
            self.candidate["engagement_score"],
            95,
        )

    def test_serialization(self):

        scored = self.run_adapter()

        payload = json.loads(
            json.dumps(
                scored.to_dict(),
                allow_nan=False,
            )
        )

        self.assertEqual(
            payload["policy_id"],
            self.context.policy_id,
        )

        self.assertEqual(
            payload["result"]["scoring_stage"],
            "preliminary",
        )


if __name__ == "__main__":

    unittest.main()
