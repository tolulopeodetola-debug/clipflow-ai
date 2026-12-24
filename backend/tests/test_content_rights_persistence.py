import unittest

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Column,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    inspect,
    select,
    text,
)

from sqlalchemy.exc import IntegrityError

from app.models import ContentRightsEvidenceRecord


class TestContentRightsPersistence(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        self.metadata = MetaData()

        for name in ("workspaces", "videos"):

            Table(
                name,
                self.metadata,
                Column(
                    "id",
                    String(36),
                    primary_key=True,
                ),
            )

        self.rights = (
            ContentRightsEvidenceRecord
            .__table__
            .to_metadata(self.metadata)
        )

        self.metadata.create_all(self.engine)

        self.workspace_id = str(uuid4())
        self.video_id = str(uuid4())

        self.now = datetime.now(timezone.utc)

        self.payload = {
            "id": str(uuid4()),
            "workspace_id": self.workspace_id,
            "video_id": self.video_id,
            "basis": "owned",
            "evidence_reference": "synthetic-test-only",
            "verified_by": "test-verifier",
            "verified_at": self.now,
            "valid_from": self.now,
            "expires_at": None,
            "editing_allowed": True,
            "redistribution_allowed": True,
            "commercial_use_allowed": True,
            "revoked": False,
            "revoked_at": None,
            "revocation_reason": None,
            "created_at": self.now,
        }

        with self.engine.begin() as db:

            db.execute(
                self.metadata.tables[
                    "workspaces"
                ].insert(),
                {"id": self.workspace_id},
            )

            db.execute(
                self.metadata.tables[
                    "videos"
                ].insert(),
                {"id": self.video_id},
            )

    def insert(self, **changes):

        payload = dict(self.payload)

        payload.update(changes)

        with self.engine.begin() as db:

            db.execute(
                self.rights.insert(),
                payload,
            )

    def assert_invalid(self, **changes):

        with self.assertRaises(IntegrityError):

            self.insert(**changes)

    def records(self):

        with self.engine.connect() as db:

            return db.execute(
                select(self.rights)
            ).mappings().all()

    def test_01_valid_owned_evidence(self):

        self.insert()

        self.assertEqual(
            self.records()[0]["basis"],
            "owned",
        )

    def test_02_valid_licensed_evidence(self):

        self.insert(basis="licensed")

        self.assertEqual(
            self.records()[0]["basis"],
            "licensed",
        )

    def test_03_valid_creator_permission(self):

        self.insert(
            basis="creator_permission"
        )

        self.assertEqual(
            len(self.records()),
            1,
        )

    def test_04_valid_public_domain(self):

        self.insert(basis="public_domain")

        self.assertEqual(
            len(self.records()),
            1,
        )

    def test_05_unknown_basis_can_be_recorded(self):

        self.insert(basis="unknown")

        self.assertEqual(
            self.records()[0]["basis"],
            "unknown",
        )

    def test_06_invalid_basis_rejected(self):

        self.assert_invalid(
            basis="invalid"
        )

    def test_07_missing_workspace_rejected(self):

        self.assert_invalid(
            workspace_id=str(uuid4())
        )

    def test_08_missing_video_rejected(self):

        self.assert_invalid(
            video_id=str(uuid4())
        )

    def test_09_blank_reference_rejected(self):

        self.assert_invalid(
            evidence_reference="   "
        )

    def test_10_oversized_reference_rejected(self):

        self.assert_invalid(
            evidence_reference="x" * 2001
        )

    def test_11_blank_verifier_rejected(self):

        self.assert_invalid(
            verified_by=" "
        )

    def test_12_oversized_verifier_rejected(self):

        self.assert_invalid(
            verified_by="x" * 201
        )

    def test_13_invalid_expiration_rejected(self):

        self.assert_invalid(
            expires_at=self.now
        )

    def test_14_future_verification_rejected(self):

        self.assert_invalid(
            verified_at=(
                self.now + timedelta(seconds=1)
            )
        )

    def test_15_incomplete_revocation_rejected(self):

        self.assert_invalid(
            revoked=True
        )

    def test_16_unexpected_revocation_time_rejected(self):

        self.assert_invalid(
            revoked_at=self.now
        )

    def test_17_unexpected_revocation_reason_rejected(self):

        self.assert_invalid(
            revocation_reason="Unexpected reason"
        )

    def test_18_revocation_before_creation_rejected(self):

        self.assert_invalid(
            revoked=True,
            revoked_at=(
                self.now - timedelta(seconds=1)
            ),
            revocation_reason="Synthetic revocation",
        )

    def test_19_blank_revocation_reason_rejected(self):

        self.assert_invalid(
            revoked=True,
            revoked_at=self.now,
            revocation_reason=" ",
        )

    def test_20_valid_revocation(self):

        self.insert()

        with self.engine.begin() as db:

            db.execute(
                self.rights.update()
                .where(
                    self.rights.c.id
                    == self.payload["id"]
                )
                .values(
                    revoked=True,
                    revoked_at=self.now,
                    revocation_reason=(
                        "Synthetic revocation"
                    ),
                )
            )

        stored = self.records()[0]

        self.assertTrue(stored["revoked"])

        self.assertEqual(
            stored["revocation_reason"],
            "Synthetic revocation",
        )

    def test_21_required_fields_reject_null(self):

        required = (
            "workspace_id",
            "video_id",
            "basis",
            "evidence_reference",
            "verified_by",
            "verified_at",
            "editing_allowed",
            "redistribution_allowed",
            "commercial_use_allowed",
            "revoked",
            "created_at",
        )

        for field in required:

            with self.subTest(field=field):

                self.assert_invalid(
                    **{field: None}
                )

    def test_22_duplicate_primary_key_rejected(self):

        self.insert()

        self.assert_invalid()

    def test_23_multiple_historical_records_allowed(self):

        self.insert()

        self.insert(
            id=str(uuid4()),
            basis="licensed",
            evidence_reference=(
                "synthetic-second-evidence"
            ),
        )

        self.assertEqual(
            len(self.records()),
            2,
        )

    def test_24_workspace_deletion_restricted(self):

        self.insert()

        with self.assertRaises(IntegrityError):

            with self.engine.begin() as db:

                db.execute(
                    self.metadata.tables[
                        "workspaces"
                    ].delete()
                )

    def test_25_video_deletion_restricted(self):

        self.insert()

        with self.assertRaises(IntegrityError):

            with self.engine.begin() as db:

                db.execute(
                    self.metadata.tables[
                        "videos"
                    ].delete()
                )

    def test_26_database_boolean_constraints(self):

        self.insert()

        for field in (
            "editing_allowed",
            "redistribution_allowed",
            "commercial_use_allowed",
            "revoked",
        ):

            with self.subTest(field=field):

                with self.assertRaises(IntegrityError):

                    with self.engine.begin() as db:

                        db.execute(
                            text(
                                "UPDATE content_rights_evidence "
                                f"SET {field} = 2"
                            )
                        )

    def test_27_schema_structure(self):

        inspector = inspect(self.engine)

        name = self.rights.name

        self.assertEqual(
            len(inspector.get_columns(name)),
            16,
        )

        self.assertEqual(
            len(inspector.get_foreign_keys(name)),
            2,
        )

        self.assertEqual(
            len(inspector.get_check_constraints(name)),
            7,
        )

        self.assertEqual(
            len(inspector.get_indexes(name)),
            2,
        )

        self.assertEqual(
            inspector.get_pk_constraint(
                name
            )["constrained_columns"],
            ["id"],
        )

    def test_28_database_integrity(self):

        self.insert()

        with self.engine.connect() as db:

            self.assertEqual(
                db.exec_driver_sql(
                    "PRAGMA integrity_check"
                ).scalar_one(),
                "ok",
            )

            self.assertEqual(
                db.exec_driver_sql(
                    "PRAGMA foreign_key_check"
                ).all(),
                [],
            )

            self.assertEqual(
                db.exec_driver_sql(
                    "PRAGMA foreign_keys"
                ).scalar_one(),
                1,
            )

    def test_29_no_publishing_authorization_fields(self):

        columns = set(
            self.rights.columns.keys()
        )

        self.assertNotIn(
            "publishing_authorized",
            columns,
        )

        self.assertNotIn(
            "platform_post_id",
            columns,
        )

        self.assertNotIn(
            "publishing_status",
            columns,
        )

    def test_30_open_ended_authorization(self):

        self.insert(
            valid_from=None,
            expires_at=None,
        )

        stored = self.records()[0]

        self.assertIsNone(
            stored["valid_from"]
        )

        self.assertIsNone(
            stored["expires_at"]
        )


if __name__ == "__main__":

    unittest.main()
