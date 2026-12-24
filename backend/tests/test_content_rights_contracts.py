import unittest

from dataclasses import replace, FrozenInstanceError
from datetime import datetime, timedelta, timezone

from app.services.content_rights_contracts import (
    ContentRightsError,
    ContentRightsEvidence,
    RightsBasis,
    evaluate_content_rights,
)


class TestContentRightsContracts(unittest.TestCase):

    def setUp(self):

        self.now = datetime(
            2026, 12, 6, 12, 0,
            tzinfo=timezone.utc,
        )

        self.valid = ContentRightsEvidence(
            basis=RightsBasis.OWNED,
            evidence_reference="test-evidence-001",
            verified_by="test-verifier",
            verified_at=self.now - timedelta(days=1),
            valid_from=self.now - timedelta(days=2),
            expires_at=self.now + timedelta(days=30),
            editing_allowed=True,
            redistribution_allowed=True,
            commercial_use_allowed=True,
        )

    def evaluate(self, evidence=None, **kwargs):

        if evidence is None:
            evidence = self.valid

        return evaluate_content_rights(
            evidence,
            now=self.now,
            **kwargs,
        )

    def assert_blocked(self, blocker, **changes):

        evidence = replace(self.valid, **changes)

        result = self.evaluate(evidence)

        self.assertFalse(result.confirmed)

        self.assertIn(blocker, result.blockers)

    def test_01_valid_owned_content(self):

        self.assertTrue(self.evaluate().confirmed)

    def test_02_valid_licensed_content(self):

        evidence = replace(
            self.valid,
            basis=RightsBasis.LICENSED,
        )

        self.assertTrue(
            self.evaluate(evidence).confirmed
        )

    def test_03_valid_creator_permission(self):

        evidence = replace(
            self.valid,
            basis=RightsBasis.CREATOR_PERMISSION,
        )

        self.assertTrue(
            self.evaluate(evidence).confirmed
        )

    def test_04_valid_public_domain(self):

        evidence = replace(
            self.valid,
            basis=RightsBasis.PUBLIC_DOMAIN,
        )

        self.assertTrue(
            self.evaluate(evidence).confirmed
        )

    def test_05_default_evidence_fails_closed(self):

        result = self.evaluate(
            ContentRightsEvidence()
        )

        self.assertFalse(result.confirmed)

    def test_06_unknown_rights(self):

        self.assert_blocked(
            "rights_basis_unknown",
            basis=RightsBasis.UNKNOWN,
        )

    def test_07_missing_evidence(self):

        self.assert_blocked(
            "authorization_evidence_missing",
            evidence_reference=None,
        )

    def test_08_missing_verifier(self):

        self.assert_blocked(
            "verifier_missing",
            verified_by=None,
        )

    def test_09_missing_verification_timestamp(self):

        self.assert_blocked(
            "verification_timestamp_missing",
            verified_at=None,
        )

    def test_10_future_verification_timestamp(self):

        self.assert_blocked(
            "verification_timestamp_in_future",
            verified_at=self.now + timedelta(seconds=1),
        )

    def test_11_future_authorization(self):

        self.assert_blocked(
            "authorization_not_yet_effective",
            valid_from=self.now + timedelta(days=1),
        )

    def test_12_expired_authorization(self):

        self.assert_blocked(
            "authorization_expired",
            expires_at=self.now - timedelta(seconds=1),
        )

    def test_13_exact_expiry_boundary(self):

        self.assert_blocked(
            "authorization_expired",
            expires_at=self.now,
        )

    def test_14_revoked_authorization(self):

        self.assert_blocked(
            "authorization_revoked",
            revoked=True,
        )

    def test_15_editing_not_authorized(self):

        self.assert_blocked(
            "editing_not_authorized",
            editing_allowed=False,
        )

    def test_16_redistribution_not_authorized(self):

        self.assert_blocked(
            "redistribution_not_authorized",
            redistribution_allowed=False,
        )

    def test_17_commercial_use_not_authorized(self):

        self.assert_blocked(
            "commercial_use_not_authorized",
            commercial_use_allowed=False,
        )

    def test_18_noncommercial_use(self):

        evidence = replace(
            self.valid,
            commercial_use_allowed=False,
        )

        result = self.evaluate(
            evidence,
            commercial_use_required=False,
        )

        self.assertTrue(result.confirmed)

    def test_19_strict_boolean_validation(self):

        for name in (
            "editing_allowed",
            "redistribution_allowed",
            "commercial_use_allowed",
            "revoked",
        ):

            for value in (
                None, 0, 1, "true", [], {},
            ):

                with self.subTest(
                    name=name,
                    value=value,
                ):

                    with self.assertRaises(
                        ContentRightsError
                    ):

                        replace(
                            self.valid,
                            **{name: value},
                        )

    def test_20_naive_timestamp_rejected(self):

        with self.assertRaises(ContentRightsError):

            replace(
                self.valid,
                verified_at=self.now.replace(tzinfo=None),
            )

    def test_21_invalid_expiry_order(self):

        with self.assertRaises(ContentRightsError):

            replace(
                self.valid,
                expires_at=self.valid.valid_from,
            )

    def test_22_empty_evidence_rejected(self):

        with self.assertRaises(ContentRightsError):

            replace(
                self.valid,
                evidence_reference="   ",
            )

    def test_23_invalid_rights_basis(self):

        with self.assertRaises(ContentRightsError):

            replace(
                self.valid,
                basis="owned",
            )

    def test_24_open_ended_authorization(self):

        evidence = replace(
            self.valid,
            expires_at=None,
        )

        self.assertTrue(
            self.evaluate(evidence).confirmed
        )

    def test_25_no_publishing_authorization(self):

        for evidence in (
            self.valid,
            ContentRightsEvidence(),
        ):

            result = self.evaluate(
                evidence
            ).to_dict()

            self.assertIs(
                result["publishing_authorized"],
                False,
            )

    def test_26_immutable_evidence(self):

        with self.assertRaises(FrozenInstanceError):

            self.valid.revoked = True

    def test_27_multiple_blockers(self):

        evidence = replace(
            self.valid,
            revoked=True,
            editing_allowed=False,
            redistribution_allowed=False,
        )

        result = self.evaluate(evidence)

        self.assertEqual(
            set(result.blockers),
            {
                "authorization_revoked",
                "editing_not_authorized",
                "redistribution_not_authorized",
            },
        )

    def test_28_invalid_evaluation_time(self):

        with self.assertRaises(ContentRightsError):

            evaluate_content_rights(
                self.valid,
                now=self.now.replace(tzinfo=None),
            )

    def test_29_invalid_commercial_requirement(self):

        with self.assertRaises(ContentRightsError):

            self.evaluate(
                commercial_use_required=1
            )

    def test_30_invalid_evidence_object(self):

        with self.assertRaises(ContentRightsError):

            evaluate_content_rights(
                {},
                now=self.now,
            )


if __name__ == "__main__":

    unittest.main()
