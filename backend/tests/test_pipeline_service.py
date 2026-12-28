import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from app.services import pipeline_service as service


class PipelineServiceTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)

        self.video_id = str(uuid.uuid4())
        self.job_id = str(uuid.uuid4())

        self.job = {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "status": "running",
            "attempt_count": 1,
            "max_clips": 2,
            "language": "en",
        }

        self.candidates = [
            {
                "candidate_id": f"{self.video_id}_{index}",
                "title": f"Candidate {index}",
                "engagement_score": score,
                "start": 40 * (index - 1),
                "end": 40 * index,
            }
            for index, score in [(1, 70), (2, 95), (3, 85)]
        ]

        self.clip_file = self.root / "working_clip.mp4"
        self.caption_file = self.root / "working_caption.ass"

        self.clip_file.write_bytes(b"test-video")
        self.caption_file.write_text("test captions")

        self.mocks = {}

        patcher = patch.object(
            service, "RESULTS_DIR", self.root / "results"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        dependencies = [
            "previous_cuts",
            "get_job",
            "get_video_file",
            "update_job_progress",
            "complete_job",
            "fail_job",
            "extract_audio",
            "transcribe_audio",
            "detect_moments",
            "score_selected_candidates",
            "score_rendered_clips",
            "render_clip",
            "run_quality_control",
        ]

        for name in dependencies:
            patcher = patch.object(service, name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)

        self.mocks["previous_cuts"].return_value = []
        self.mocks["get_job"].return_value = self.job

        self.mocks["get_video_file"].return_value = (
            self.clip_file
        )

        self.mocks["extract_audio"].return_value = {
            "duration_seconds": 120,
            "audio_path": "test.wav",
        }

        self.mocks["transcribe_audio"].return_value = {
            "language": "en",
            "duration_seconds": 120,
            "words": [{"text": "hello"}],
        }

        self.mocks["detect_moments"].return_value = {
            "model": "test-model",
            "candidates": self.candidates,
        }

        def mock_preliminary_scoring(
            *,
            video_id,
            candidates,
            transcript_payload,
        ):

            return {
                "schema_version": "1.0",
                "scoring_stage": "preliminary",
                "policy_id": None,
                "policy_version": None,
                "status": (
                    "failed"
                    if candidates
                    else "skipped"
                ),
                "scores": [],
                "failures": [
                    {
                        "source_candidate_id": (
                            candidate["candidate_id"]
                        ),
                        "category": "configuration",
                        "retryable": False,
                        "message": "Mock scoring unavailable.",
                    }
                    for candidate in candidates
                ],
                "summary": {
                    "requested": len(candidates),
                    "scored": 0,
                    "failed": len(candidates),
                },
            }

        self.mocks[
            "score_selected_candidates"
        ].side_effect = mock_preliminary_scoring


        self.mocks["render_clip"].return_value = {
            "clip_path": str(self.clip_file),
            "captions": {
                "caption_file": str(self.caption_file),
            },
        }

        self.mocks["run_quality_control"].return_value = {
            "status": "passed",
            "checks": [],
        }


        def mock_final_scoring(
            *,
            video_id,
            clips,
            transcript_payload,
            preliminary_batch,
        ):

            reviewable = [
                clip
                for clip in clips
                if clip["status"] in {
                    "passed",
                    "passed_with_warnings",
                }
            ]

            return {
                "schema_version": "1.0",
                "scoring_stage": "final",
                "policy_id": preliminary_batch.get(
                    "policy_id"
                ),
                "policy_version": preliminary_batch.get(
                    "policy_version"
                ),
                "status": (
                    "failed"
                    if reviewable
                    else "skipped"
                ),
                "scores": [],
                "failures": [
                    {
                        "source_candidate_id": (
                            clip["candidate_id"]
                        ),
                        "clip_asset_id": (
                            clip["clip_asset_id"]
                        ),
                        "category": "configuration",
                        "retryable": False,
                        "message": "Mock scoring unavailable.",
                    }
                    for clip in reviewable
                ],
                "summary": {
                    "requested": len(reviewable),
                    "scored": 0,
                    "failed": len(reviewable),
                    "skipped": len(clips) - len(reviewable),
                },
            }

        self.mocks[
            "score_rendered_clips"
        ].side_effect = mock_final_scoring


    def execute(self):
        return service.execute_pipeline(self.job_id)

    def test_successful_pipeline(self):
        result = self.execute()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["summary"]["reviewable_clips"], 2
        )

        self.mocks["complete_job"].assert_called_once_with(
            self.job_id
        )
        self.mocks["fail_job"].assert_not_called()

    def test_highest_scoring_candidates_selected(self):
        result = self.execute()

        scores = [
            clip["candidate"]["engagement_score"]
            for clip in result["clips"]
        ]

        self.assertEqual(scores, [95, 85])

    def test_language_configuration_is_forwarded(self):
        self.execute()

        self.mocks["transcribe_audio"].assert_called_once_with(
            video_id=self.video_id,
            language="en",
        )

    def test_assets_are_preserved(self):
        result = self.execute()
        assets = result["clips"][0]["assets"]

        saved_clip = Path(assets["clip_path"])
        saved_caption = Path(assets["caption_path"])

        self.assertTrue(saved_clip.is_file())
        self.assertTrue(saved_caption.is_file())

        self.clip_file.write_bytes(b"new-working-output")

        self.assertEqual(
            saved_clip.read_bytes(), b"test-video"
        )

    def test_result_is_persisted(self):
        result = self.execute()
        saved = service.get_pipeline_result(self.job_id)

        self.assertEqual(saved, result)

    def test_no_candidates_completes_job(self):
        self.mocks["detect_moments"].return_value = {
            "candidates": [],
        }

        result = self.execute()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["summary"]["reviewable_clips"], 0
        )

        self.mocks["render_clip"].assert_not_called()

    def test_audio_extraction_failure(self):
        self.mocks["extract_audio"].side_effect = RuntimeError(
            "Audio extraction failed"
        )

        with self.assertLogs(
            'app.services.pipeline_service',
            level='ERROR',
        ) as captured_logs:
            result = self.execute()

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.assertEqual(result["status"], "failed")
        self.mocks["transcribe_audio"].assert_not_called()
        self.mocks["fail_job"].assert_called_once()

    def test_transcription_failure(self):
        self.mocks["transcribe_audio"].side_effect = RuntimeError(
            "Transcription failed"
        )

        with self.assertLogs(
            'app.services.pipeline_service',
            level='ERROR',
        ) as captured_logs:
            result = self.execute()

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.assertEqual(result["status"], "failed")
        self.mocks["detect_moments"].assert_not_called()

    def test_moment_detection_failure(self):
        self.mocks["detect_moments"].side_effect = HTTPException(
            status_code=502,
            detail="AI service unavailable",
        )

        with self.assertLogs(
            'app.services.pipeline_service',
            level='ERROR',
        ) as captured_logs:
            result = self.execute()

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(
            result["error_message"],
            "AI service unavailable",
        )

    def test_partial_render_failure(self):
        successful_render = (
            self.mocks["render_clip"].return_value
        )

        self.mocks["render_clip"].side_effect = [
            RuntimeError("Rendering failed"),
            successful_render,
        ]

        with self.assertLogs(
            'app.services.pipeline_service',
            level='ERROR',
        ) as captured_logs:
            result = self.execute()

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["summary"]["failed_clips"], 1
        )
        self.assertEqual(
            result["summary"]["reviewable_clips"], 1
        )

    def test_quality_control_warning(self):
        self.mocks["run_quality_control"].return_value = {
            "status": "passed_with_warnings",
        }

        result = self.execute()

        self.assertEqual(
            result["summary"]["warning_clips"], 2
        )
        self.assertEqual(
            result["clips"][0]["review_status"],
            "pending_review",
        )

    def test_partial_quality_control_failure(self):
        self.mocks["run_quality_control"].side_effect = [
            {"status": "failed"},
            {"status": "passed"},
        ]

        result = self.execute()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(
            result["clips"][0]["review_status"],
            "not_ready",
        )
        self.assertEqual(
            result["summary"]["reviewable_clips"], 1
        )

    def test_all_clips_fail(self):
        self.mocks["run_quality_control"].return_value = {
            "status": "failed",
        }

        with self.assertLogs(
            'app.services.pipeline_service',
            level='ERROR',
        ) as captured_logs:
            result = self.execute()

        self.assertTrue(
            any(
                record.exc_info is not None
                and isinstance(
                    record.exc_info[1], RuntimeError
                )
                and str(record.exc_info[1]) == (
                    'All selected clips failed processing or quality control.'
                )
                for record in captured_logs.records
            )
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(
            result["summary"]["failed_clips"], 2
        )

        self.mocks["complete_job"].assert_not_called()

    def test_progress_is_monotonic(self):
        self.execute()

        progress = [
            call.args[2]
            for call in self.mocks[
                "update_job_progress"
            ].call_args_list
        ]

        self.assertEqual(progress, sorted(progress))
        self.assertEqual(progress[-1], 99)

    def test_queued_job_cannot_execute(self):
        self.job["status"] = "queued"

        with self.assertRaises(HTTPException):
            self.execute()

        self.mocks["extract_audio"].assert_not_called()

    def test_retry_preserves_previous_attempt(self):
        first = self.execute()

        first_path = Path(
            first["clips"][0]["assets"]["clip_path"]
        )

        self.job["attempt_count"] = 2
        self.clip_file.write_bytes(b"second-attempt-video")

        second = self.execute()

        second_path = Path(
            second["clips"][0]["assets"]["clip_path"]
        )

        self.assertNotEqual(first_path, second_path)

        self.assertEqual(
            first_path.read_bytes(), b"test-video"
        )

        self.assertEqual(
            second_path.read_bytes(),
            b"second-attempt-video",
        )

    def test_same_attempt_cannot_execute_twice(self):
        self.execute()

        with self.assertRaises(FileExistsError):
            self.execute()


    def test_preliminary_scoring_before_rendering(self):

        execution_order = []

        original_scoring = self.mocks[
            "score_selected_candidates"
        ].side_effect

        def track_scoring(**kwargs):

            execution_order.append("scoring")

            return original_scoring(**kwargs)

        def track_rendering(*args, **kwargs):

            execution_order.append("rendering")

            return self.mocks[
                "render_clip"
            ].return_value

        self.mocks[
            "score_selected_candidates"
        ].side_effect = track_scoring

        self.mocks[
            "render_clip"
        ].side_effect = track_rendering

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        self.assertEqual(
            execution_order,
            ["scoring", "rendering", "rendering"],
        )

    def test_preliminary_scoring_selected_candidates(self):

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        scorer = self.mocks[
            "score_selected_candidates"
        ]

        scorer.assert_called_once()

        arguments = scorer.call_args.kwargs

        self.assertEqual(
            arguments["video_id"],
            self.video_id,
        )

        self.assertEqual(
            len(arguments["candidates"]),
            2,
        )

        self.assertEqual(
            [
                candidate["engagement_score"]
                for candidate in arguments["candidates"]
            ],
            [95, 85],
        )

    def test_preliminary_scoring_receives_transcript(self):

        service.execute_pipeline(
            self.job_id
        )

        arguments = self.mocks[
            "score_selected_candidates"
        ].call_args.kwargs

        self.assertIs(
            arguments["transcript_payload"],
            self.mocks[
                "transcribe_audio"
            ].return_value,
        )

    def test_preliminary_scoring_failure_allows_rendering(self):

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        self.assertEqual(
            result["preliminary_scoring"]["status"],
            "failed",
        )

        self.assertEqual(
            result["preliminary_scoring"]["scores"],
            [],
        )

        self.assertEqual(
            result["preliminary_scoring"]["summary"]["failed"],
            2,
        )

        self.assertEqual(
            self.mocks["render_clip"].call_count,
            2,
        )

        self.mocks["complete_job"].assert_called_once()

    def test_preliminary_scoring_artifact_saved(self):

        import json

        result = service.execute_pipeline(
            self.job_id
        )

        artifacts = list(
            (self.root / "results").rglob(
                "result.json"
            )
        )

        self.assertEqual(
            len(artifacts),
            1,
        )

        artifact = json.loads(
            artifacts[0].read_text()
        )

        self.assertEqual(
            artifact["preliminary_scoring"],
            result["preliminary_scoring"],
        )

    def test_preliminary_scoring_empty_candidates(self):

        self.mocks[
            "detect_moments"
        ].return_value = {
            "model": "test-model",
            "candidates": [],
        }

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        self.assertEqual(
            result["preliminary_scoring"]["status"],
            "skipped",
        )

        self.assertEqual(
            result["preliminary_scoring"]["summary"]["requested"],
            0,
        )

        self.mocks["render_clip"].assert_not_called()

    def test_preliminary_scoring_progress(self):

        service.execute_pipeline(
            self.job_id
        )

        calls = [
            call.args
            for call in self.mocks[
                "update_job_progress"
            ].call_args_list
        ]

        scoring_call = (
            self.job_id,
            "preliminary_scoring",
            45,
        )

        rendering_call = (
            self.job_id,
            "rendering_and_quality_control",
            55,
        )

        self.assertIn(
            scoring_call,
            calls,
        )

        self.assertLess(
            calls.index(scoring_call),
            calls.index(rendering_call),
        )


    def test_final_scoring_after_rendering(self):

        order = []

        original_final = self.mocks[
            "score_rendered_clips"
        ].side_effect

        def render(*args, **kwargs):

            order.append("render")

            return self.mocks[
                "render_clip"
            ].return_value

        def final_score(**kwargs):

            order.append("final")

            return original_final(**kwargs)

        self.mocks[
            "render_clip"
        ].side_effect = render

        self.mocks[
            "score_rendered_clips"
        ].side_effect = final_score

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        self.assertEqual(
            order,
            ["render", "render", "final"],
        )

    def test_reserved_asset_ids_are_unique(self):

        from uuid import UUID

        result = service.execute_pipeline(
            self.job_id
        )

        identifiers = [
            clip["clip_asset_id"]
            for clip in result["clips"]
            if clip.get("assets")
        ]

        self.assertEqual(
            len(identifiers),
            2,
        )

        self.assertEqual(
            len(set(identifiers)),
            2,
        )

        for identifier in identifiers:

            self.assertEqual(
                str(UUID(identifier)),
                identifier,
            )

    def test_final_scoring_receives_preliminary_policy(self):

        result = service.execute_pipeline(
            self.job_id
        )

        arguments = self.mocks[
            "score_rendered_clips"
        ].call_args.kwargs

        self.assertIs(
            arguments["preliminary_batch"],
            result["preliminary_scoring"],
        )

    def test_final_scoring_receives_reserved_ids(self):

        result = service.execute_pipeline(
            self.job_id
        )

        arguments = self.mocks[
            "score_rendered_clips"
        ].call_args.kwargs

        self.assertEqual(
            [
                clip["clip_asset_id"]
                for clip in arguments["clips"]
            ],
            [
                clip["clip_asset_id"]
                for clip in result["clips"]
            ],
        )

    def test_final_scoring_failure_preserves_clips(self):

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["status"],
            "completed",
        )

        self.assertEqual(
            result["final_scoring"]["status"],
            "failed",
        )

        self.assertEqual(
            result["summary"]["reviewable_clips"],
            2,
        )

        self.mocks["complete_job"].assert_called_once()

    def test_final_scoring_artifact_saved(self):

        import json

        result = service.execute_pipeline(
            self.job_id
        )

        artifacts = list(
            (self.root / "results").rglob(
                "result.json"
            )
        )

        self.assertEqual(
            len(artifacts),
            1,
        )

        artifact = json.loads(
            artifacts[0].read_text()
        )

        self.assertEqual(
            artifact["final_scoring"],
            result["final_scoring"],
        )

        self.assertEqual(
            artifact["clips"],
            result["clips"],
        )

    def test_final_scoring_progress_order(self):

        service.execute_pipeline(
            self.job_id
        )

        calls = [
            call.args
            for call in self.mocks[
                "update_job_progress"
            ].call_args_list
        ]

        final_call = (
            self.job_id,
            "final_scoring",
            97,
        )

        completion_call = (
            self.job_id,
            "finalizing",
            99,
        )

        self.assertIn(
            final_call,
            calls,
        )

        self.assertLess(
            calls.index(final_call),
            calls.index(completion_call),
        )

    def test_final_scoring_empty_candidates(self):

        self.mocks[
            "detect_moments"
        ].return_value = {
            "model": "test-model",
            "candidates": [],
        }

        result = service.execute_pipeline(
            self.job_id
        )

        self.assertEqual(
            result["final_scoring"]["status"],
            "skipped",
        )

        self.assertEqual(
            result["final_scoring"]["summary"]["requested"],
            0,
        )




if __name__ == "__main__":
    unittest.main()
