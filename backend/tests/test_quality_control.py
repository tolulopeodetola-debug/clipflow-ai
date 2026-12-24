
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.quality_control import (
    analyze_captions,
    check_file,
    check_streams,
    determine_status,
    make_check,
    run_quality_control,
)


class QualityControlTests(unittest.TestCase):

    def test_missing_video_file_fails(self):
        path = Path("/tmp/clipflow_missing_video.mp4")

        result = check_file(path)

        self.assertFalse(result["passed"])
        self.assertEqual(result["severity"], "error")

    def test_empty_video_file_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "empty.mp4"
            video_path.write_bytes(b"")

            result = check_file(video_path)

            self.assertFalse(result["passed"])

    def test_nonempty_video_file_passes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "clip.mp4"
            video_path.write_bytes(b"video-data")

            result = check_file(video_path)

            self.assertTrue(result["passed"])
            self.assertGreater(
                result["details"]["file_size_bytes"],
                0,
            )

    def test_valid_video_and_audio_streams_pass(self):
        data = {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 720,
                    "height": 1280,
                    "duration": "48.96",
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "duration": "48.96",
                },
            ],
            "format": {
                "duration": "48.96",
            },
        }

        checks, video_duration, audio_duration = check_streams(data)

        self.assertEqual(video_duration, 48.96)
        self.assertEqual(audio_duration, 48.96)
        self.assertTrue(all(check["passed"] for check in checks))

    def test_wrong_video_resolution_fails(self):
        data = {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1920,
                    "height": 1080,
                    "duration": "48.96",
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "duration": "48.96",
                },
            ],
            "format": {
                "duration": "48.96",
            },
        }

        checks, _, _ = check_streams(data)

        resolution_check = next(
            check for check in checks
            if check["name"] == "video_resolution"
        )

        self.assertFalse(resolution_check["passed"])

    def test_missing_audio_stream_fails(self):
        data = {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 720,
                    "height": 1280,
                    "duration": "48.96",
                },
            ],
            "format": {
                "duration": "48.96",
            },
        }

        checks, _, audio_duration = check_streams(data)

        audio_check = next(
            check for check in checks
            if check["name"] == "audio_stream"
        )

        self.assertFalse(audio_check["passed"])
        self.assertIsNone(audio_duration)

    def test_audio_video_duration_difference_is_warning(self):
        data = {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 720,
                    "height": 1280,
                    "duration": "48.96",
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "duration": "47.50",
                },
            ],
            "format": {
                "duration": "48.96",
            },
        }

        checks, _, _ = check_streams(data)

        sync_check = next(
            check for check in checks
            if check["name"] == "audio_video_duration_sync"
        )

        self.assertFalse(sync_check["passed"])
        self.assertEqual(sync_check["severity"], "warning")

    def test_valid_caption_file_passes(self):
        ass_content = """[Script Info]
Title: Test

[V4+ Styles]
Style: Caption,Verdana,76

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Caption,,0,0,0,,Hello world
Dialogue: 0,0:00:01.00,0:00:02.00,Caption,,0,0,0,,This is a test
"""

        with tempfile.TemporaryDirectory() as temp_dir:
            caption_path = Path(temp_dir) / "captions.ass"
            caption_path.write_text(
                ass_content,
                encoding="utf-8",
            )

            checks = analyze_captions(
                caption_path,
                video_duration=10.0,
            )

            self.assertTrue(
                all(check["passed"] for check in checks)
            )

    def test_caption_events_outside_video_duration_fail(self):
        ass_content = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:09.00,0:00:12.00,Caption,,0,0,0,,Late caption
"""

        with tempfile.TemporaryDirectory() as temp_dir:
            caption_path = Path(temp_dir) / "captions.ass"
            caption_path.write_text(
                ass_content,
                encoding="utf-8",
            )

            checks = analyze_captions(
                caption_path,
                video_duration=10.0,
            )

            timestamp_check = next(
                check for check in checks
                if check["name"] == "caption_timestamps"
            )

            self.assertFalse(timestamp_check["passed"])

    def test_missing_caption_file_fails(self):
        checks = analyze_captions(
            Path("/tmp/clipflow_missing_captions.ass"),
            video_duration=48.96,
        )

        self.assertFalse(checks[0]["passed"])

    def test_error_failure_determines_failed_status(self):
        checks = [
            make_check(
                "video_codec",
                False,
                "error",
                "Wrong codec.",
            )
        ]

        self.assertEqual(
            determine_status(checks),
            "failed",
        )

    def test_warning_failure_determines_warning_status(self):
        checks = [
            make_check(
                "black_frames",
                False,
                "warning",
                "Long black section.",
            )
        ]

        self.assertEqual(
            determine_status(checks),
            "passed_with_warnings",
        )

    def test_all_passing_checks_determine_passed_status(self):
        checks = [
            make_check(
                "video_codec",
                True,
                "error",
                "Correct codec.",
            ),
            make_check(
                "audio_codec",
                True,
                "error",
                "Correct audio.",
            ),
        ]

        self.assertEqual(
            determine_status(checks),
            "passed",
        )

    def test_missing_video_returns_failed_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            missing_path = Path(temp_dir) / "missing.mp4"

            report = run_quality_control(missing_path)

            self.assertEqual(report["status"], "failed")
            self.assertEqual(
                report["summary"]["failed_checks"],
                1,
            )

    @patch("app.services.quality_control.analyze_audio_silence")
    @patch("app.services.quality_control.analyze_visual_anomalies")
    @patch("app.services.quality_control.inspect_media_file")
    def test_complete_qc_pipeline_passes(
        self,
        mock_inspect,
        mock_visual,
        mock_audio,
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "clip.mp4"
            video_path.write_bytes(b"test-video-data")

            mock_inspect.return_value = {
                "streams": [
                    {
                        "codec_type": "video",
                        "codec_name": "h264",
                        "width": 720,
                        "height": 1280,
                        "duration": "48.96",
                    },
                    {
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "duration": "48.96",
                    },
                ],
                "format": {
                    "duration": "48.96",
                },
            }

            mock_visual.return_value = {
                "black_events": [],
                "freeze_events": [],
                "longest_black_seconds": 0,
                "longest_freeze_seconds": 0,
            }

            mock_audio.return_value = {
                "silence_events": [],
                "longest_silence_seconds": 0,
            }

            report = run_quality_control(video_path)

            self.assertEqual(report["status"], "passed")
            self.assertGreater(
                report["summary"]["passed_checks"],
                0,
            )
            self.assertEqual(
                report["summary"]["failed_checks"],
                0,
            )


if __name__ == "__main__":
    unittest.main()
