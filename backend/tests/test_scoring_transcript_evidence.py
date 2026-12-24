import copy
import json
import unittest

from app.services.scoring_transcript_evidence import (
    TranscriptEvidenceError,
    extract_transcript_evidence,
)


class TranscriptEvidenceTests(unittest.TestCase):

    def setUp(self):

        self.payload = {
            "duration_seconds": 60,
            "words": [
                {
                    "start": 0,
                    "end": 1,
                    "text": "Outside",
                },
                {
                    "start": 9.5,
                    "end": 10.5,
                    "text": "Boundary",
                },
                {
                    "start": 11,
                    "end": 12,
                    "text": "Watch",
                },
                {
                    "start": 12,
                    "end": 13,
                    "text": "this!",
                },
                {
                    "start": 14.5,
                    "end": 15.5,
                    "text": "Crossing",
                },
                {
                    "start": 20,
                    "end": 21,
                    "text": "Amazing",
                },
                {
                    "start": 21,
                    "end": 22,
                    "text": "comeback!",
                },
                {
                    "start": 29.5,
                    "end": 30.5,
                    "text": "Ending",
                },
                {
                    "start": 35,
                    "end": 36,
                    "text": "Outside",
                },
            ],
        }

    def extract(self, start=10, end=30):

        return extract_transcript_evidence(
            self.payload,
            start,
            end,
        )

    def test_candidate_transcript(self):

        self.assertEqual(
            self.extract().transcript,
            "Watch this! Crossing Amazing comeback!",
        )

    def test_outside_words_excluded(self):

        self.assertNotIn(
            "Outside",
            self.extract().transcript,
        )

    def test_boundary_words_excluded(self):

        result = self.extract()

        self.assertEqual(
            result.boundary_words_excluded,
            2,
        )

        self.assertNotIn(
            "Boundary",
            result.transcript,
        )

        self.assertNotIn(
            "Ending",
            result.transcript,
        )

    def test_opening_transcript(self):

        self.assertEqual(
            self.extract().opening_transcript,
            "Watch this!",
        )

    def test_opening_boundary_word_excluded(self):

        self.assertNotIn(
            "Crossing",
            self.extract().opening_transcript,
        )

    def test_opening_window(self):

        self.assertEqual(
            self.extract().opening_duration_seconds,
            5,
        )

    def test_short_candidate_opening_window(self):

        result = self.extract(11, 14)

        self.assertEqual(
            result.opening_duration_seconds,
            3,
        )

    def test_relative_timestamps(self):

        word = self.extract().words[0]

        self.assertEqual(word.relative_start, 1)
        self.assertEqual(word.relative_end, 2)

    def test_source_timestamps_preserved(self):

        word = self.extract().words[0]

        self.assertEqual(word.source_start, 11)
        self.assertEqual(word.source_end, 12)

    def test_word_count(self):

        self.assertEqual(
            self.extract().word_count,
            5,
        )

    def test_opening_word_count(self):

        self.assertEqual(
            self.extract().opening_word_count,
            2,
        )

    def test_duration(self):

        self.assertEqual(
            self.extract().duration_seconds,
            20,
        )

    def test_speech_duration(self):

        self.assertAlmostEqual(
            self.extract().speech_seconds,
            6,
        )

    def test_speech_coverage(self):

        self.assertAlmostEqual(
            self.extract().speech_coverage,
            30,
        )

    def test_overlapping_speech_not_double_counted(self):

        payload = {
            "words": [
                {
                    "start": 0,
                    "end": 3,
                    "text": "First",
                },
                {
                    "start": 2,
                    "end": 5,
                    "text": "Second",
                },
            ],
        }

        result = extract_transcript_evidence(
            payload,
            0,
            10,
        )

        self.assertEqual(
            result.speech_seconds,
            5,
        )

        self.assertEqual(
            result.speech_coverage,
            50,
        )

    def test_empty_words(self):

        self.payload["words"] = []

        result = self.extract()

        self.assertFalse(result.has_transcript)

        self.assertFalse(
            result.has_opening_evidence
        )

        self.assertEqual(result.speech_coverage, 0)

        self.assertEqual(result.evidence, ())

    def test_missing_words(self):

        del self.payload["words"]

        self.assertFalse(
            self.extract().has_transcript
        )

    def test_no_opening_speech(self):

        result = self.extract(15.5, 30)

        self.assertTrue(result.has_transcript)

        self.assertFalse(
            result.has_opening_evidence
        )

        self.assertFalse(
            any(
                item.reference.startswith("opening:")
                for item in result.evidence
            )
        )

    def test_opening_reference(self):

        result = self.extract()

        self.assertEqual(
            result.evidence[0].reference,
            "opening:10.000-15.000",
        )

        self.assertEqual(
            result.evidence[0].source.value,
            "transcript",
        )

    def test_timing_evidence(self):

        self.assertTrue(
            any(
                item.reference.startswith(
                    "transcript_timing:"
                )
                for item in self.extract().evidence
            )
        )

    def test_invalid_candidate_interval(self):

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract(30, 10)

    def test_zero_candidate_duration(self):

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract(10, 10)

    def test_candidate_exceeds_source_duration(self):

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract(10, 61)

    def test_invalid_candidate_timestamps(self):

        for value in [
            -1,
            True,
            "10",
            float("nan"),
            float("inf"),
        ]:

            with self.subTest(value=value):

                with self.assertRaises(
                    TranscriptEvidenceError
                ):

                    self.extract(value, 30)

    def test_invalid_word_interval(self):

        self.payload["words"][0]["end"] = -1

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()

    def test_reversed_word_interval(self):

        self.payload["words"][2]["end"] = 10

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()

    def test_invalid_word_text(self):

        self.payload["words"][0]["text"] = 123

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()

    def test_invalid_words_container(self):

        self.payload["words"] = {}

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()

    def test_unsorted_words(self):

        expected = self.extract().transcript

        self.payload["words"].reverse()

        self.assertEqual(
            self.extract().transcript,
            expected,
        )

    def test_zero_duration_word_excluded(self):

        self.payload["words"].append({
            "start": 16,
            "end": 16,
            "text": "ZeroDuration",
        })

        self.assertNotIn(
            "ZeroDuration",
            self.extract().transcript,
        )

    def test_empty_word_text_excluded(self):

        self.payload["words"].append({
            "start": 16,
            "end": 17,
            "text": "   ",
        })

        self.assertEqual(
            self.extract().word_count,
            5,
        )

    def test_input_not_mutated(self):

        original = copy.deepcopy(self.payload)

        self.extract()

        self.assertEqual(
            self.payload,
            original,
        )

    def test_serializable_result(self):

        result = self.extract()

        serialized = json.dumps(
            result.to_dict(),
            allow_nan=False,
        )

        self.assertIsInstance(
            serialized,
            str,
        )

    def test_deterministic_extraction(self):

        self.assertEqual(
            self.extract().to_dict(),
            self.extract().to_dict(),
        )

    def test_language_confidence_not_scoring_confidence(self):

        self.payload["language_probability"] = 0.999

        result = self.extract().to_dict()

        self.assertNotIn(
            "confidence",
            result,
        )

    def test_full_source_transcript_not_used(self):

        self.payload["full_text"] = (
            "Unrelated source content"
        )

        self.assertNotIn(
            "Unrelated",
            self.extract().transcript,
        )

    def test_missing_word_timestamps_rejected(self):

        del self.payload["words"][0]["start"]

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()

    def test_word_exceeds_source_duration(self):

        self.payload["words"].append({
            "start": 59,
            "end": 61,
            "text": "Invalid",
        })

        with self.assertRaises(
            TranscriptEvidenceError
        ):

            self.extract()


if __name__ == "__main__":

    unittest.main()
