import unittest

from datetime import datetime, timedelta, timezone
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import (
    Column,
    ForeignKey,
    String,
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.orm import (
    DeclarativeBase,
    Session,
    Mapped,
    mapped_column,
)

from app.models import ContentRightsEvidenceRecord

from app.services.content_rights_verification_service import (
    ContentRightsVerificationError,
    verify_content_rights,
)


class FixtureBase(DeclarativeBase):
    pass


class FixtureWorkspace(FixtureBase):

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )


class FixtureVideo(FixtureBase):

    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id"),
        nullable=False,
    )


class TestContentRightsVerification(unittest.TestCase):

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

        ContentRightsEvidenceRecord.__table__.to_metadata(
            FixtureBase.metadata
        )

        FixtureBase.metadata.create_all(
            self.engine
        )

        self.db = Session(self.engine)

        self.addCleanup(self.db.close)

        self.workspace_id = str(uuid4())

        self.other_workspace_id = str(uuid4())

        self.video_id = str(uuid4())

        self.now = datetime(
            2026, 12, 6, 12, 0,
            tzinfo=timezone.utc,
        )

        self.db.add_all([
            FixtureWorkspace(
                id=self.workspace_id
            ),
            FixtureWorkspace(
                id=self.other_workspace_id
            ),
        ])

        self.db.flush()

        self.db.add(
            FixtureVideo(
                id=self.video_id,
                workspace_id=self.workspace_id,
            )
        )

        self.db.commit()

        patcher = patch(
            "app.services."
            "content_rights_verification_service.Video",
            FixtureVideo,
        )

        patcher.start()

        self.addCleanup(patcher.stop)

    def add_evidence(self, **changes):

        payload = {
            "id": str(uuid4()),
            "workspace_id": self.workspace_id,
            "video_id": self.video_id,
            "basis": "owned",
            "evidence_reference": "synthetic-test-only",
            "verified_by": "test-verifier",
            "verified_at": (
                self.now - timedelta(days=2)
            ),
            "valid_from": (
                self.now - timedelta(days=3)
            ),
            "expires_at": (
                self.now + timedelta(days=30)
            ),
            "editing_allowed": True,
            "redistribution_allowed": True,
            "commercial_use_allowed": True,
            "revoked": False,
            "revoked_at": None,
            "revocation_reason": None,
            "created_at": (
                self.now - timedelta(days=1)
            ),
        }

        payload.update(changes)

        record = ContentRightsEvidenceRecord(
            **payload
        )

        self.db.add(record)

        self.db.commit()

        return record

    def verify(self, **changes):

        parameters = {
            "workspace_id": self.workspace_id,
            "video_id": self.video_id,
            "now": self.now,
        }

        parameters.update(changes)

        return verify_content_rights(
            self.db,
            **parameters,
        )

    def assert_blocked(self, blocker, **changes):

        self.add_evidence(**changes)

        result = self.verify()

        self.assertFalse(result.confirmed)

        self.assertIn(
            blocker,
            result.blockers,
        )

    def test_01_missing_evidence(self):

        result = self.verify()

        self.assertFalse(result.confirmed)

        self.assertIn(
            "authorization_evidence_missing",
            result.blockers,
        )

    def test_02_valid_owned_content(self):

        record = self.add_evidence()

        result = self.verify()

        self.assertTrue(result.confirmed)

        self.assertEqual(
            result.evidence_id,
            record.id,
        )

    def test_03_valid_licensed_content(self):

        self.add_evidence(
            basis="licensed"
        )

        self.assertTrue(
            self.verify().confirmed
        )

    def test_04_valid_creator_permission(self):

        self.add_evidence(
            basis="creator_permission"
        )

        self.assertTrue(
            self.verify().confirmed
        )

    def test_05_valid_public_domain(self):

        self.add_evidence(
            basis="public_domain"
        )

        self.assertTrue(
            self.verify().confirmed
        )

    def test_06_unknown_basis(self):

        self.assert_blocked(
            "rights_basis_unknown",
            basis="unknown",
        )

    def test_07_missing_source_video(self):

        result = self.verify(
            video_id=str(uuid4())
        )

        self.assertIn(
            "source_video_not_found",
            result.blockers,
        )

    def test_08_cross_workspace_access(self):

        self.add_evidence()

        result = self.verify(
            workspace_id=self.other_workspace_id
        )

        self.assertIn(
            "source_video_not_found",
            result.blockers,
        )

    def test_09_evidence_workspace_mismatch(self):

        self.assert_blocked(
            "authorization_workspace_mismatch",
            workspace_id=self.other_workspace_id,
        )

    def test_10_expired_authorization(self):

        self.assert_blocked(
            "authorization_expired",
            expires_at=(
                self.now - timedelta(seconds=1)
            ),
        )

    def test_11_exact_expiration_boundary(self):

        self.assert_blocked(
            "authorization_expired",
            expires_at=self.now,
        )

    def test_12_future_authorization_start(self):

        self.assert_blocked(
            "authorization_not_yet_effective",
            valid_from=(
                self.now + timedelta(days=1)
            ),
        )

    def test_13_revoked_authorization(self):

        self.assert_blocked(
            "authorization_revoked",
            revoked=True,
            revoked_at=self.now,
            revocation_reason="Synthetic revocation",
        )

    def test_14_editing_prohibited(self):

        self.assert_blocked(
            "editing_not_authorized",
            editing_allowed=False,
        )

    def test_15_redistribution_prohibited(self):

        self.assert_blocked(
            "redistribution_not_authorized",
            redistribution_allowed=False,
        )

    def test_16_commercial_use_prohibited(self):

        self.assert_blocked(
            "commercial_use_not_authorized",
            commercial_use_allowed=False,
        )

    def test_17_noncommercial_evaluation(self):

        self.add_evidence(
            commercial_use_allowed=False
        )

        self.assertTrue(
            self.verify(
                commercial_use_required=False
            ).confirmed
        )

    def test_18_open_ended_authorization(self):

        self.add_evidence(
            valid_from=None,
            expires_at=None,
        )

        self.assertTrue(
            self.verify().confirmed
        )

    def test_19_latest_evidence_selected(self):

        self.add_evidence()

        latest = self.add_evidence(
            basis="licensed",
            created_at=self.now,
        )

        result = self.verify()

        self.assertEqual(
            result.evidence_id,
            latest.id,
        )

    def test_20_revoked_latest_blocks_old_valid_record(self):

        self.add_evidence()

        latest = self.add_evidence(
            created_at=self.now,
            revoked=True,
            revoked_at=self.now,
            revocation_reason="Synthetic revocation",
        )

        result = self.verify()

        self.assertFalse(result.confirmed)

        self.assertEqual(
            result.evidence_id,
            latest.id,
        )

        self.assertIn(
            "authorization_revoked",
            result.blockers,
        )

    def test_21_invalid_latest_blocks_old_valid_record(self):

        self.add_evidence()

        self.add_evidence(
            created_at=self.now,
            basis="unknown",
        )

        self.assertFalse(
            self.verify().confirmed
        )

    def test_22_ambiguous_latest_history(self):

        self.add_evidence()

        self.add_evidence()

        result = self.verify()

        self.assertIn(
            "authorization_history_ambiguous",
            result.blockers,
        )

    def test_23_future_record_rejected(self):

        self.assert_blocked(
            "authorization_record_in_future",
            created_at=(
                self.now + timedelta(days=1)
            ),
        )

    def test_24_future_revocation_rejected(self):

        self.assert_blocked(
            "authorization_evidence_inconsistent",
            revoked=True,
            revoked_at=(
                self.now + timedelta(days=1)
            ),
            revocation_reason="Synthetic revocation",
        )

    def test_25_invalid_workspace_identifier(self):

        with self.assertRaises(
            ContentRightsVerificationError
        ):

            self.verify(workspace_id="")

    def test_26_invalid_video_identifier(self):

        with self.assertRaises(
            ContentRightsVerificationError
        ):

            self.verify(video_id=None)

    def test_27_naive_evaluation_time_rejected(self):

        with self.assertRaises(
            ContentRightsVerificationError
        ):

            self.verify(
                now=self.now.replace(tzinfo=None)
            )

    def test_28_strict_commercial_requirement(self):

        with self.assertRaises(
            ContentRightsVerificationError
        ):

            self.verify(
                commercial_use_required=1
            )

    def test_29_no_publishing_authorization(self):

        self.add_evidence()

        result = self.verify().to_dict()

        self.assertTrue(
            result["content_rights_confirmed"]
        )

        self.assertIs(
            result["publishing_authorized"],
            False,
        )

        self.assertEqual(
            result["platform_validation"],
            "not_performed",
        )

    def test_30_read_only_verification(self):

        record = self.add_evidence()

        before = self.db.scalar(
            select(func.count())
            .select_from(
                ContentRightsEvidenceRecord
            )
        )

        for _ in range(3):

            self.assertTrue(
                self.verify().confirmed
            )

        after = self.db.scalar(
            select(func.count())
            .select_from(
                ContentRightsEvidenceRecord
            )
        )

        self.assertEqual(before, after)

        self.assertFalse(record.revoked)

        self.assertFalse(self.db.new)

        self.assertFalse(self.db.dirty)

        self.assertFalse(self.db.deleted)


if __name__ == "__main__":

    unittest.main()
