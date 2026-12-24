import copy
import json
import unittest

from dataclasses import replace
from uuid import uuid4
from unittest.mock import patch

from app.services.scoring_config import (
    get_default_scoring_configuration,
)

from app.services.pipeline_scoring_service import (
    PipelineScoringContext,
    PipelineScoringError,
    score_pipeline_final_clip,
)

from app.services.scoring_input_service import (
    ScoringInputAssemblyError,
)

from app.services.scoring_engine import (
    ScoringExecutionError,
)

import test_scoring_engine as engine_tests


class PipelineFinalScoringTests(unittest.TestCase):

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

        self.asset_id = str(uuid4())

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

        self.report = {
            "status": "passed",
            "summary": {
                "total_checks": 3,
                "passed_checks": 3,
                "failed_checks": 0,
                "warning_checks": 0,
            },
            "checks": [
                {
                    "name": "file_integrity",
                    "passed": True,
                    "severity": "error",
                },
                {
                    "name": "black_frames",
                    "passed": True,
                    "severity": "error",
                },
                {
                    "name": "audio_silence",
                    "passed": True,
                    "severity": "warning",
                },
            ],
            "media": {
                "duration_seconds": 45,
                "audio_duration_seconds": 45,
            },
            "visual_analysis": {
                "black_events": [],
                "freeze_events": [],
                "longest_black_seconds": 0,
                "longest_freeze_seconds": 0,
            },
            "audio_analysis": {
                "silence_events": [],
                "longest_silence_seconds": 0,
            },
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
            "clip_asset_id": self.asset_id,
            "quality_status": "passed",
            "quality_report": self.report,
        }

        arguments.update(overrides)

        with patch(
            "app.services.scoring_engine.score_final"
        ) as scorer:

            def execute(
                scoring_input,
                configuration,
                **kwargs,
            ):

                self.fixture.configuration = (
                    configuration
                )

                return self.fixture.run_scoring(
                    scoring_input,
                    missing=(
                        "trending",
                        "views",
                        "audience_relevance",
                        "uniqueness",
                        "hook",
                    ),
                )

            scorer.side_effect = execute

            return score_pipeline_final_clip(
                **arguments
            )

    def test_final_stage(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.result.scoring_stage.value,
            "final",
        )

    def test_asset_identity_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.clip_asset_id,
            self.asset_id,
        )

        self.assertEqual(
            scored.result.clip_asset_id,
            self.asset_id,
        )

    def test_candidate_identity_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.source_candidate_id,
            self.candidate["candidate_id"],
        )

    def test_workspace_identity_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.workspace_id,
            self.context.workspace_id,
        )

    def test_policy_snapshot_preserved(self):

        context = replace(
            self.context,
            policy_id="historical-policy",
            policy_version=3,
        )

        scored = self.run_adapter(
            context=context
        )

        self.assertEqual(
            scored.policy_id,
            "historical-policy",
        )

        self.assertEqual(
            scored.policy_version,
            3,
        )

    def test_quality_status_preserved(self):

        scored = self.run_adapter()

        self.assertEqual(
            scored.scoring_input.quality_status,
            "passed",
        )

    def test_rendered_evidence_included(self):

        scored = self.run_adapter()

        sources = {
            item.source.value
            for item in scored.scoring_input.evidence
        }

        self.assertTrue({
            "transcript",
            "quality_control",
            "visual_analysis",
            "audio_analysis",
            "content_metadata",
        }.issubset(sources))

    def test_transcript_boundaries_preserved(self):

        scored = self.run_adapter()

        self.assertIn(
            "Watch",
            scored.scoring_input.transcript,
        )

        self.assertNotIn(
            "Outside",
            scored.scoring_input.transcript,
        )

    def test_invalid_asset_identity_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            self.run_adapter(
                clip_asset_id="invalid-uuid"
            )

    def test_missing_asset_identity_rejected(self):

        with self.assertRaises(
            PipelineScoringError
        ):

            self.run_adapter(
                clip_asset_id=None
            )

    def test_missing_candidate_identity_rejected(self):

        candidate = dict(self.candidate)

        candidate.pop("candidate_id")

        with self.assertRaises(
            PipelineScoringError
        ):

            self.run_adapter(
                candidate=candidate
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

    def test_missing_quality_report_rejected(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.run_adapter(
                quality_report=None
            )

    def test_quality_status_mismatch_rejected(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.run_adapter(
                quality_status="failed"
            )

    def test_small_duration_difference_accepted(self):

        report = copy.deepcopy(
            self.report
        )

        report["media"]["duration_seconds"] = 45.02

        scored = self.run_adapter(
            quality_report=report
        )

        self.assertEqual(
            scored.result.scoring_stage.value,
            "final",
        )

    def test_large_duration_difference_rejected(self):

        report = copy.deepcopy(
            self.report
        )

        report["media"]["duration_seconds"] = 47

        with self.assertRaises(
            PipelineScoringError
        ):

            self.run_adapter(
                quality_report=report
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

    def test_failed_quality_blocks(self):

        report = copy.deepcopy(
            self.report
        )

        report["status"] = "failed"

        report["checks"][0]["passed"] = False

        report["summary"].update(
            passed_checks=2,
            failed_checks=1,
        )

        scored = self.run_adapter(
            quality_status="failed",
            quality_report=report,
        )

        self.assertEqual(
            scored.result.evaluation
            .eligibility_status.value,
            "blocked",
        )

        self.assertIn(
            "quality_control_failed",
            scored.result.evaluation.blockers,
        )

    def test_quality_warning_preserved(self):

        report = copy.deepcopy(
            self.report
        )

        report["status"] = (
            "passed_with_warnings"
        )

        report["checks"][2]["passed"] = False

        report["summary"].update(
            passed_checks=2,
            warning_checks=1,
        )

        scored = self.run_adapter(
            quality_status="passed_with_warnings",
            quality_report=report,
        )

        self.assertEqual(
            scored.scoring_input.quality_status,
            "passed_with_warnings",
        )

        self.assertNotIn(
            "quality_control_failed",
            scored.result.evaluation.blockers,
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
            payload["result"]["scoring_stage"],
            "final",
        )

        self.assertEqual(
            payload["scoring_input"]["clip_asset_id"],
            self.asset_id,
        )

    def test_original_inputs_unchanged(self):

        candidate = copy.deepcopy(
            self.candidate
        )

        transcript = copy.deepcopy(
            self.transcript
        )

        report = copy.deepcopy(
            self.report
        )

        self.run_adapter()

        self.assertEqual(
            self.candidate,
            candidate,
        )

        self.assertEqual(
            self.transcript,
            transcript,
        )

        self.assertEqual(
            self.report,
            report,
        )

    def test_provider_failure_propagates(self):

        with patch(
            "app.services.scoring_engine.score_final",
            side_effect=ScoringExecutionError(
                "Provider unavailable.",
                category="provider_retryable",
                retryable=True,
            ),
        ):

            with self.assertRaises(
                ScoringExecutionError
            ) as caught:

                score_pipeline_final_clip(
                    context=self.context,
                    candidate=self.candidate,
                    transcript_payload=self.transcript,
                    clip_asset_id=self.asset_id,
                    quality_status="passed",
                    quality_report=self.report,
                )

        self.assertTrue(
            caught.exception.retryable
        )


if __name__ == "__main__":

    unittest.main()
