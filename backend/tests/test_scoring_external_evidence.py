import copy
import json
import unittest

from app.services.scoring_contracts import (
    ScoringEvidence,
)

from app.services.scoring_external_evidence import (
    EXTERNAL_EVIDENCE_SOURCES,
    ExternalEvidenceError,
    collect_external_evidence,
)


class ExternalEvidenceTests(unittest.TestCase):

    def setUp(self):

        # Synthetic fixtures for testing only.
        # These are not actual market observations.

        self.records = [
            {
                "source": "trend_data",
                "description": (
                    "Synthetic trend observation."
                ),
                "reference": "test:trend:1",
            },
            {
                "source": "historical_analytics",
                "description": (
                    "Synthetic historical performance."
                ),
                "reference": "test:analytics:1",
            },
            {
                "source": "audience_profile",
                "description": (
                    "Synthetic audience profile."
                ),
                "reference": "test:audience:1",
            },
            {
                "source": "duplicate_analysis",
                "description": (
                    "Synthetic duplicate comparison."
                ),
                "reference": "test:duplicate:1",
            },
        ]

    def test_no_evidence(self):

        result = collect_external_evidence()

        self.assertEqual(result.evidence_count, 0)

        self.assertFalse(result.is_complete)

        self.assertEqual(
            result.missing_sources,
            EXTERNAL_EVIDENCE_SOURCES,
        )

    def test_empty_list(self):

        result = collect_external_evidence([])

        self.assertEqual(result.evidence_count, 0)

    def test_complete_evidence(self):

        result = collect_external_evidence(
            self.records
        )

        self.assertTrue(result.is_complete)

        self.assertEqual(result.evidence_count, 4)

        self.assertEqual(result.missing_sources, ())

    def test_partial_evidence(self):

        result = collect_external_evidence(
            self.records[:2]
        )

        self.assertFalse(result.is_complete)

        self.assertEqual(result.evidence_count, 2)

        self.assertEqual(
            result.missing_sources,
            (
                "audience_profile",
                "duplicate_analysis",
            ),
        )

    def test_available_dimensions(self):

        result = collect_external_evidence(
            self.records
        )

        self.assertEqual(
            result.available_dimensions,
            (
                "trending",
                "views",
                "audience_relevance",
                "uniqueness",
            ),
        )

    def test_missing_dimensions(self):

        result = collect_external_evidence(
            self.records[:1]
        )

        self.assertEqual(
            result.missing_dimensions,
            (
                "views",
                "audience_relevance",
                "uniqueness",
            ),
        )

    def test_scoring_evidence_instances(self):

        records = [
            ScoringEvidence.model_validate(record)
            for record in self.records
        ]

        result = collect_external_evidence(records)

        self.assertTrue(result.is_complete)

    def test_tuple_input(self):

        result = collect_external_evidence(
            tuple(self.records)
        )

        self.assertTrue(result.is_complete)

    def test_invalid_container(self):

        for value in ({}, "invalid", 123, True):

            with self.subTest(value=value):

                with self.assertRaises(
                    ExternalEvidenceError
                ):

                    collect_external_evidence(value)

    def test_invalid_record(self):

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence([123])

    def test_unsupported_source(self):

        self.records[0]["source"] = "transcript"

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_unknown_source(self):

        self.records[0]["source"] = "unknown"

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_missing_reference(self):

        del self.records[0]["reference"]

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_empty_reference(self):

        self.records[0]["reference"] = "   "

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_reference_normalization(self):

        self.records[0]["reference"] = (
            "  test:trend:1  "
        )

        result = collect_external_evidence(
            self.records
        )

        self.assertEqual(
            result.evidence[0].reference,
            "test:trend:1",
        )

    def test_opening_reference_rejected(self):

        self.records[0]["reference"] = "opening:0-5"

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_duplicate_reference_rejected(self):

        records = [
            self.records[0],
            copy.deepcopy(self.records[0]),
        ]

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(records)

    def test_multiple_records_per_source(self):

        extra = copy.deepcopy(self.records[0])

        extra["reference"] = "test:trend:2"

        result = collect_external_evidence(
            self.records + [extra]
        )

        self.assertEqual(result.evidence_count, 5)

        self.assertEqual(
            len(result.available_sources),
            4,
        )

    def test_invalid_description(self):

        self.records[0]["description"] = ""

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_unknown_record_field(self):

        self.records[0]["unexpected"] = "value"

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(self.records)

    def test_maximum_records(self):

        records = [
            {
                **self.records[0],
                "reference": f"test:trend:{index}",
            }
            for index in range(100)
        ]

        result = collect_external_evidence(records)

        self.assertEqual(result.evidence_count, 100)

    def test_excessive_records(self):

        with self.assertRaises(
            ExternalEvidenceError
        ):

            collect_external_evidence(
                [self.records[0]] * 101
            )

    def test_input_not_mutated(self):

        before = copy.deepcopy(self.records)

        collect_external_evidence(self.records)

        self.assertEqual(self.records, before)

    def test_serializable_result(self):

        result = collect_external_evidence(
            self.records
        )

        serialized = json.dumps(
            result.to_dict(),
            allow_nan=False,
        )

        self.assertIsInstance(serialized, str)

    def test_deterministic_result(self):

        first = collect_external_evidence(
            self.records
        )

        second = collect_external_evidence(
            self.records
        )

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    def test_canonical_source_order(self):

        result = collect_external_evidence(
            list(reversed(self.records))
        )

        self.assertEqual(
            result.available_sources,
            EXTERNAL_EVIDENCE_SOURCES,
        )


if __name__ == "__main__":

    unittest.main()
