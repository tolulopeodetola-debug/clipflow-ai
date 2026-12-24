import unittest

from dataclasses import fields, replace, FrozenInstanceError

from app.services.autopilot_readiness_contracts import (
    AutopilotReadinessError,
    MandatoryReadinessEvidence,
    MandatoryReadinessResult,
    evaluate_mandatory_readiness,
)


class TestMandatoryReadinessContracts(unittest.TestCase):

    def setUp(self):

        self.valid = MandatoryReadinessEvidence(
            **{
                field.name: True
                for field in fields(
                    MandatoryReadinessEvidence
                )
            }
        )

    def test_01_all_requirements_satisfied(self):

        result = evaluate_mandatory_readiness(
            self.valid
        )

        self.assertTrue(result.ready)

        self.assertEqual(result.blockers, ())

    def test_02_default_evidence_fails_closed(self):

        result = evaluate_mandatory_readiness(
            MandatoryReadinessEvidence()
        )

        self.assertFalse(result.ready)

        self.assertEqual(
            len(result.blockers),
            16,
        )

    def test_03_every_requirement_is_mandatory(self):

        for field in fields(self.valid):

            with self.subTest(field=field.name):

                evidence = replace(
                    self.valid,
                    **{field.name: False},
                )

                result = evaluate_mandatory_readiness(
                    evidence
                )

                self.assertFalse(result.ready)

                self.assertEqual(
                    result.blockers,
                    (field.name,),
                )

    def test_04_multiple_blockers_preserved(self):

        evidence = replace(
            self.valid,
            human_hold_clear=False,
            content_rights_confirmed=False,
            metadata_valid=False,
        )

        result = evaluate_mandatory_readiness(
            evidence
        )

        self.assertFalse(result.ready)

        self.assertEqual(
            set(result.blockers),
            {
                "human_hold_clear",
                "content_rights_confirmed",
                "metadata_valid",
            },
        )

    def test_05_strict_boolean_validation(self):

        invalid_values = [
            None,
            0,
            1,
            "true",
            "false",
            [],
            {},
            1.0,
        ]

        for field in fields(self.valid):

            for value in invalid_values:

                with self.subTest(
                    field=field.name,
                    value=value,
                ):

                    with self.assertRaises(
                        AutopilotReadinessError
                    ):

                        replace(
                            self.valid,
                            **{field.name: value},
                        )

    def test_06_invalid_evidence_object(self):

        for value in [None, {}, True, [], "ready"]:

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotReadinessError
                ):

                    evaluate_mandatory_readiness(
                        value
                    )

    def test_07_approval_alone_is_insufficient(self):

        evidence = MandatoryReadinessEvidence(
            lifecycle_approved=True,
            review_approved=True,
            approval_provenance_confirmed=True,
        )

        result = evaluate_mandatory_readiness(
            evidence
        )

        self.assertFalse(result.ready)

    def test_08_missing_rights_blocks_handoff(self):

        evidence = replace(
            self.valid,
            content_rights_confirmed=False,
        )

        result = evaluate_mandatory_readiness(
            evidence
        )

        self.assertFalse(result.ready)

        self.assertIn(
            "content_rights_confirmed",
            result.blockers,
        )

    def test_09_active_hold_blocks_handoff(self):

        evidence = replace(
            self.valid,
            human_hold_clear=False,
        )

        self.assertFalse(
            evaluate_mandatory_readiness(
                evidence
            ).ready
        )

    def test_10_duplicate_handoff_blocked(self):

        evidence = replace(
            self.valid,
            handoff_not_recorded=False,
        )

        self.assertFalse(
            evaluate_mandatory_readiness(
                evidence
            ).ready
        )

    def test_11_disabled_autopilot_blocks_handoff(self):

        evidence = replace(
            self.valid,
            autopilot_enabled=False,
        )

        self.assertFalse(
            evaluate_mandatory_readiness(
                evidence
            ).ready
        )

    def test_12_disabled_handoff_blocks_progression(self):

        evidence = replace(
            self.valid,
            automatic_handoff_enabled=False,
        )

        self.assertFalse(
            evaluate_mandatory_readiness(
                evidence
            ).ready
        )

    def test_13_missing_provenance_blocks_handoff(self):

        evidence = replace(
            self.valid,
            approval_provenance_confirmed=False,
        )

        self.assertFalse(
            evaluate_mandatory_readiness(
                evidence
            ).ready
        )

    def test_14_serialized_result_contains_all_checks(self):

        result = evaluate_mandatory_readiness(
            self.valid
        ).to_dict()

        self.assertEqual(
            result["schema_version"],
            "1.0",
        )

        self.assertEqual(
            len(result["checks"]),
            16,
        )

        self.assertTrue(
            all(result["checks"].values())
        )

        self.assertTrue(
            result["mandatory_readiness_confirmed"]
        )

    def test_15_blocked_serialization(self):

        result = evaluate_mandatory_readiness(
            MandatoryReadinessEvidence()
        ).to_dict()

        self.assertFalse(result["ready"])

        self.assertFalse(
            result["mandatory_readiness_confirmed"]
        )

        self.assertEqual(
            len(result["blockers"]),
            16,
        )

    def test_16_readiness_never_authorizes_publishing(self):

        for evidence in [
            self.valid,
            MandatoryReadinessEvidence(),
        ]:

            result = evaluate_mandatory_readiness(
                evidence
            ).to_dict()

            self.assertIs(
                result["publishing_authorized"],
                False,
            )

            self.assertIs(
                result["automatic_approval_authorized"],
                False,
            )

            self.assertIs(
                result["handoff_created"],
                False,
            )

            self.assertEqual(
                result["platform_validation"],
                "not_performed",
            )

    def test_17_evidence_is_immutable(self):

        with self.assertRaises(FrozenInstanceError):

            self.valid.content_rights_confirmed = False

    def test_18_result_is_immutable(self):

        result = evaluate_mandatory_readiness(
            self.valid
        )

        with self.assertRaises(FrozenInstanceError):

            result.evidence = MandatoryReadinessEvidence()

    def test_19_serialized_mutation_does_not_change_result(self):

        result = evaluate_mandatory_readiness(
            self.valid
        )

        payload = result.to_dict()

        payload["checks"]["human_hold_clear"] = False

        payload["blockers"].append("synthetic")

        self.assertTrue(result.ready)

        self.assertEqual(result.blockers, ())

    def test_20_direct_result_construction_is_validated(self):

        with self.assertRaises(
            AutopilotReadinessError
        ):

            MandatoryReadinessResult(
                evidence={},
            )


if __name__ == "__main__":

    unittest.main()
