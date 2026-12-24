import copy
import json
import unittest

from app.services.scoring_contracts import (
    ScoringStage,
)

from app.services.scoring_input_service import (
    ScoringInputAssemblyError,
    assemble_scoring_input,
    assemble_preliminary_input,
    assemble_final_input,
)

from app.services.scoring_prompt import (
    build_evidence_catalog,
    build_scoring_messages,
)


class ScoringInputServiceTests(unittest.TestCase):

    def setUp(self):

        self.base = {
            "workspace_id": "workspace-test",
            "source_video_id": "video-test",
            "source_candidate_id": "candidate-test",
            "title": "Synthetic test clip",
            "start_seconds": 10.0,
            "end_seconds": 55.0,
            "hook": "Suggested hook",
            "summary": "Synthetic clip summary",
            "niche": "entertainment",
            "transcript_payload": {
                "video_id": "video-test",
                "duration_seconds": 100.0,
                "words": [
                    {
                        "start": 10.0,
                        "end": 11.0,
                        "text": "Hello",
                    },
                    {
                        "start": 11.0,
                        "end": 12.0,
                        "text": "everyone",
                    },
                    {
                        "start": 25.0,
                        "end": 26.0,
                        "text": "Welcome",
                    },
                    {
                        "start": 60.0,
                        "end": 61.0,
                        "text": "Outside",
                    },
                ],
            },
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
                    "severity": "error",
                },
            ],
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
            "media": {
                "duration_seconds": 45.0,
                "audio_duration_seconds": 45.0,
            },
        }

        self.external = [
            {
                "source": source,
                "description": (
                    f"Synthetic {source} fixture."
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

    def preliminary(self, **overrides):

        return assemble_preliminary_input(
            **{
                **self.base,
                **overrides,
            }
        )

    def final(self, **overrides):

        return assemble_final_input(
            **{
                **self.base,
                "clip_asset_id": "asset-test",
                "quality_status": "passed",
                "quality_report": self.report,
                **overrides,
            }
        )

    def test_preliminary_stage(self):

        result = self.preliminary()

        self.assertEqual(
            result.scoring_input.scoring_stage,
            ScoringStage.PRELIMINARY,
        )

        self.assertIsNone(
            result.rendered_result
        )

    def test_final_stage(self):

        result = self.final()

        self.assertEqual(
            result.scoring_input.scoring_stage,
            ScoringStage.FINAL,
        )

        self.assertIsNotNone(
            result.rendered_result
        )

    def test_transcript_extraction(self):

        result = self.preliminary()

        self.assertEqual(
            result.scoring_input.transcript,
            "Hello everyone Welcome",
        )

    def test_outside_words_excluded(self):

        result = self.preliminary()

        self.assertNotIn(
            "Outside",
            result.scoring_input.transcript,
        )

    def test_opening_evidence(self):

        result = self.preliminary()

        self.assertTrue(
            result.has_opening_evidence
        )

    def test_missing_external_evidence(self):

        result = self.preliminary()

        self.assertEqual(
            len(result.missing_external_dimensions),
            4,
        )

    def test_complete_external_evidence(self):

        result = self.preliminary(
            external_evidence=self.external
        )

        self.assertEqual(
            result.missing_external_dimensions,
            (),
        )

    def test_partial_external_evidence(self):

        result = self.preliminary(
            external_evidence=self.external[:1]
        )

        self.assertEqual(
            len(result.missing_external_dimensions),
            3,
        )

    def test_final_combines_sources(self):

        result = self.final(
            external_evidence=self.external
        )

        self.assertEqual(
            set(result.available_sources),
            {
                "transcript",
                "quality_control",
                "visual_analysis",
                "audio_analysis",
                "content_metadata",
                "trend_data",
                "historical_analytics",
                "audience_profile",
                "duplicate_analysis",
            },
        )

    def test_missing_words(self):

        transcript = copy.deepcopy(
            self.base["transcript_payload"]
        )

        transcript["words"] = []

        result = self.preliminary(
            transcript_payload=transcript
        )

        self.assertEqual(
            result.scoring_input.transcript,
            "",
        )

        self.assertFalse(
            result.has_opening_evidence
        )

        self.assertNotIn(
            "transcript",
            result.available_sources,
        )

    def test_wrong_source_video(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                source_video_id="wrong-video"
            )

    def test_missing_source_video(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                source_video_id=""
            )

    def test_missing_transcript_identity(self):

        transcript = copy.deepcopy(
            self.base["transcript_payload"]
        )

        del transcript["video_id"]

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                transcript_payload=transcript
            )

    def test_invalid_transcript_container(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                transcript_payload=[]
            )

    def test_invalid_candidate_interval(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                start_seconds=55.0,
                end_seconds=10.0,
            )

    def test_candidate_outside_video(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                end_seconds=120.0
            )

    def test_invalid_stage(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            assemble_scoring_input(
                **self.base,
                scoring_stage="invalid",
            )

    def test_preliminary_rejects_asset(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                clip_asset_id="asset-test"
            )

    def test_preliminary_rejects_quality_status(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                quality_status="passed"
            )

    def test_preliminary_rejects_quality_report(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                quality_report=self.report
            )

    def test_final_requires_asset(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.final(
                clip_asset_id=None
            )

    def test_final_requires_quality_status(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.final(
                quality_status=None
            )

    def test_final_requires_quality_report(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.final(
                quality_report=None
            )

    def test_quality_status_mismatch(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.final(
                quality_status="failed"
            )

    def test_failed_quality_preserved(self):

        report = copy.deepcopy(self.report)

        report["status"] = "failed"

        report["checks"][0]["passed"] = False

        report["summary"]["passed_checks"] = 2

        report["summary"]["failed_checks"] = 1

        result = self.final(
            quality_status="failed",
            quality_report=report,
        )

        self.assertEqual(
            result.scoring_input.quality_status,
            "failed",
        )

        self.assertFalse(
            result.rendered_result.quality_accepted
        )

    def test_invalid_external_evidence(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                external_evidence=[123]
            )

    def test_invalid_title(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(title="")

    def test_invalid_workspace(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(workspace_id="")

    def test_original_reference_preserved(self):

        result = self.final(
            external_evidence=self.external
        )

        references = {
            item.reference
            for item in result.scoring_input.evidence
        }

        self.assertIn(
            "test:trend_data:1",
            references,
        )

        self.assertIn(
            "rendered:quality_control",
            references,
        )

    def test_evidence_catalog_compatibility(self):

        result = self.final(
            external_evidence=self.external
        )

        catalog = build_evidence_catalog(
            result.scoring_input
        )

        references = [
            item["reference"]
            for item in catalog
        ]

        self.assertEqual(
            len(references),
            len(set(references)),
        )

    def test_prompt_compatibility(self):

        result = self.final(
            external_evidence=self.external
        )

        messages = build_scoring_messages(
            result.scoring_input
        )

        self.assertEqual(len(messages), 2)

    def test_input_not_mutated(self):

        original = copy.deepcopy(self.base)

        report = copy.deepcopy(self.report)

        external = copy.deepcopy(self.external)

        self.final(
            external_evidence=self.external
        )

        self.assertEqual(self.base, original)

        self.assertEqual(self.report, report)

        self.assertEqual(self.external, external)

    def test_serializable_result(self):

        result = self.final()

        serialized = json.dumps(
            result.to_dict(),
            allow_nan=False,
        )

        self.assertIsInstance(serialized, str)

    def test_deterministic_result(self):

        first = self.final()

        second = self.final()

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    def test_preliminary_stage_override(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.preliminary(
                scoring_stage="final"
            )

    def test_final_stage_override(self):

        with self.assertRaises(
            ScoringInputAssemblyError
        ):

            self.final(
                scoring_stage="preliminary"
            )


if __name__ == "__main__":

    unittest.main()
