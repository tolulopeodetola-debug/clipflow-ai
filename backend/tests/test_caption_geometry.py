
import unittest

from app.services.caption_geometry import (
    build_geometry_report,
    group_words,
    validate_word_entries,
)


class CaptionGeometryTests(unittest.TestCase):

    def setUp(self):
        self.words = [
            {"start": 0.00, "end": 0.26, "text": "So,"},
            {"start": 0.32, "end": 0.46, "text": "this"},
            {"start": 0.46, "end": 1.08, "text": "TikToker"},
            {"start": 1.08, "end": 1.66, "text": "is"},
            {"start": 1.66, "end": 1.88, "text": "in"},
            {"start": 1.88, "end": 2.48, "text": "big"},
            {"start": 2.48, "end": 3.04, "text": "trouble."},
        ]

    def test_groups_words_in_sets_of_four(self):
        groups = group_words(self.words, group_size=4)

        self.assertEqual(len(groups), 2)
        self.assertEqual(len(groups[0]), 4)
        self.assertEqual(len(groups[1]), 3)

    def test_grouping_preserves_word_order(self):
        groups = group_words(self.words, group_size=4)

        flattened = [
            word["text"]
            for group in groups
            for word in group
        ]

        self.assertEqual(
            flattened,
            [word["text"] for word in self.words],
        )

    def test_word_validation_preserves_timestamps(self):
        validated = validate_word_entries(self.words)

        self.assertEqual(validated[0]["start"], 0.0)
        self.assertEqual(validated[0]["end"], 0.26)
        self.assertEqual(validated[0]["text"], "So,")

    def test_invalid_timestamps_are_rejected(self):
        invalid_words = [
            {"start": 2.0, "end": 1.0, "text": "invalid"}
        ]

        with self.assertRaises(ValueError):
            validate_word_entries(invalid_words)

    def test_geometry_report_contains_all_words(self):
        transcript = {
            "video_id": "geometry-test",
            "duration_seconds": 3.04,
            "words": self.words,
        }

        report = build_geometry_report(transcript)

        summary = report["summary"]

        self.assertEqual(summary["total_words"], 7)
        self.assertEqual(summary["total_caption_groups"], 2)
        self.assertEqual(
            summary["valid_groups"] + summary["invalid_groups"],
            2,
        )

    def test_caption_group_timing_uses_first_and_last_word(self):
        transcript = {
            "video_id": "geometry-test",
            "duration_seconds": 3.04,
            "words": self.words,
        }

        report = build_geometry_report(transcript)
        first_group = report["caption_groups"][0]

        self.assertAlmostEqual(first_group["start"], 0.0)
        self.assertAlmostEqual(first_group["end"], 1.66)
        self.assertAlmostEqual(first_group["duration"], 1.66)

    def test_group_text_preserves_punctuation(self):
        transcript = {
            "video_id": "geometry-test",
            "duration_seconds": 3.04,
            "words": self.words,
        }

        report = build_geometry_report(transcript)

        self.assertEqual(
            report["caption_groups"][0]["text"],
            "So, this TikToker is",
        )

        self.assertEqual(
            report["caption_groups"][1]["text"],
            "in big trouble.",
        )

    def test_report_contains_layout_and_position(self):
        transcript = {
            "video_id": "geometry-test",
            "duration_seconds": 3.04,
            "words": self.words,
        }

        report = build_geometry_report(transcript)

        for group in report["caption_groups"]:
            if group["status"] == "valid":
                self.assertIn("layout", group)
                self.assertIn("position", group)
                self.assertIn("edge_clearances", group)


if __name__ == "__main__":
    unittest.main()
