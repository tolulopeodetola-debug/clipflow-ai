import copy
import json
import unittest

from app.services.scoring_rendered_evidence import (
    RenderedEvidenceError,
    extract_rendered_evidence,
)


class RenderedEvidenceTests(unittest.TestCase):

    def setUp(self):

        self.report = {
            "status": "passed",
            "video_path": "/private/storage/video.mp4",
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
                    "message": "File exists.",
                },
                {
                    "name": "black_frames",
                    "passed": True,
                    "severity": "warning",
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

    def extract(self, **kwargs):

        return extract_rendered_evidence(
            self.report,
            **kwargs,
        )

    def mark_warning(self):

        self.report["status"] = "passed_with_warnings"

        self.report["checks"][1]["passed"] = False

        self.report["summary"].update(
            passed_checks=2,
            warning_checks=1,
        )

    def mark_failure(self):

        self.report["status"] = "failed"

        self.report["checks"][0]["passed"] = False

        self.report["summary"].update(
            passed_checks=2,
            failed_checks=1,
        )

    def test_passed_report(self):

        result = self.extract()

        self.assertTrue(result.quality_accepted)

        self.assertEqual(result.quality_status, "passed")

    def test_warning_report(self):

        self.mark_warning()

        result = self.extract()

        self.assertTrue(result.quality_accepted)

        self.assertEqual(result.warning_checks, 1)

        self.assertEqual(
            result.warning_check_names,
            ("black_frames",),
        )

    def test_failed_report(self):

        self.mark_failure()

        result = self.extract()

        self.assertFalse(result.quality_accepted)

        self.assertEqual(result.failed_checks, 1)

        self.assertEqual(
            result.failed_check_names,
            ("file_integrity",),
        )

    def test_complete_evidence_sources(self):

        self.assertEqual(
            set(self.extract().available_sources),
            {
                "quality_control",
                "visual_analysis",
                "audio_analysis",
                "content_metadata",
            },
        )

    def test_four_evidence_records(self):

        self.assertEqual(
            len(self.extract().evidence),
            4,
        )

    def test_missing_visual_analysis(self):

        del self.report["visual_analysis"]

        self.assertNotIn(
            "visual_analysis",
            self.extract().available_sources,
        )

    def test_missing_audio_analysis(self):

        del self.report["audio_analysis"]

        self.assertNotIn(
            "audio_analysis",
            self.extract().available_sources,
        )

    def test_missing_media(self):

        del self.report["media"]

        result = self.extract()

        self.assertIsNone(result.duration_seconds)

        self.assertNotIn(
            "content_metadata",
            result.available_sources,
        )

    def test_empty_analysis(self):

        self.report["visual_analysis"] = {}

        self.report["audio_analysis"] = {}

        self.assertEqual(
            len(self.extract().evidence),
            2,
        )

    def test_early_failure_without_summary(self):

        self.mark_failure()

        self.report["summary"] = {}

        self.report["visual_analysis"] = {}

        self.report["audio_analysis"] = {}

        self.report["media"] = {}

        result = self.extract()

        self.assertFalse(result.quality_accepted)

        self.assertEqual(len(result.evidence), 1)

    def test_invalid_report(self):

        with self.assertRaises(RenderedEvidenceError):

            extract_rendered_evidence([])

    def test_invalid_status(self):

        self.report["status"] = "unknown"

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_status_mismatch(self):

        with self.assertRaises(RenderedEvidenceError):

            self.extract(
                expected_quality_status="failed"
            )

    def test_matching_status(self):

        result = self.extract(
            expected_quality_status="passed"
        )

        self.assertTrue(result.quality_accepted)

    def test_inconsistent_quality_status(self):

        self.mark_failure()

        self.report["status"] = "passed"

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_inconsistent_summary(self):

        self.report["summary"]["passed_checks"] = 2

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_summary_count(self):

        self.report["summary"]["failed_checks"] = False

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_missing_checks(self):

        del self.report["checks"]

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_empty_checks(self):

        self.report["checks"] = []

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_duplicate_check(self):

        self.report["checks"].append(
            copy.deepcopy(self.report["checks"][0])
        )

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_check_result(self):

        self.report["checks"][0]["passed"] = 1

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_check_severity(self):

        self.report["checks"][0]["severity"] = "unknown"

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_check_name(self):

        self.report["checks"][0]["name"] = "/private/path"

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_visual_measurements(self):

        for value in (
            -1,
            True,
            "0",
            float("nan"),
            float("inf"),
        ):

            with self.subTest(value=value):

                self.report["visual_analysis"][
                    "longest_black_seconds"
                ] = value

                with self.assertRaises(
                    RenderedEvidenceError
                ):

                    self.extract()

    def test_missing_visual_measurement(self):

        del self.report["visual_analysis"][
            "longest_freeze_seconds"
        ]

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_audio_measurement(self):

        self.report["audio_analysis"][
            "longest_silence_seconds"
        ] = -1

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_measurement_exceeds_duration(self):

        self.report["visual_analysis"][
            "longest_black_seconds"
        ] = 50

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_event_container(self):

        self.report["audio_analysis"][
            "silence_events"
        ] = {}

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_invalid_media_duration(self):

        self.report["media"]["duration_seconds"] = 0

        with self.assertRaises(RenderedEvidenceError):

            self.extract()

    def test_missing_audio_duration(self):

        self.report["media"][
            "audio_duration_seconds"
        ] = None

        self.assertIsNone(
            self.extract().audio_duration_seconds
        )

    def test_no_opening_evidence_invented(self):

        self.assertFalse(
            any(
                item.reference.startswith("opening:")
                for item in self.extract().evidence
            )
        )

    def test_no_internal_path_leakage(self):

        self.report["checks"][0]["message"] = (
            "/private/storage/secret.mp4"
        )

        serialized = json.dumps(
            self.extract().to_dict()
        )

        self.assertNotIn("/private/", serialized)

    def test_no_face_evidence_invented(self):

        serialized = json.dumps(
            self.extract().to_dict()
        )

        self.assertNotIn("face_count", serialized)

        self.assertNotIn(
            "face_detection_rate",
            serialized,
        )

    def test_input_not_mutated(self):

        before = copy.deepcopy(self.report)

        self.extract()

        self.assertEqual(self.report, before)

    def test_serializable_result(self):

        result = self.extract()

        serialized = json.dumps(
            result.to_dict(),
            allow_nan=False,
        )

        self.assertIsInstance(serialized, str)

    def test_deterministic_extraction(self):

        self.assertEqual(
            self.extract().to_dict(),
            self.extract().to_dict(),
        )


if __name__ == "__main__":

    unittest.main()
