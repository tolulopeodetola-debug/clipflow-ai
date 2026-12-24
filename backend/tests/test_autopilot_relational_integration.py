from isolated_data import copy_fixture
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
    text,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Workspace,
    ClipAsset,
    ClipScore,
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
)




NOW = datetime(
    2026, 12, 6, 12, 0,
    tzinfo=timezone.utc,
)


class TestAutopilotRelationalIntegration(
    unittest.TestCase
):

    def setUp(self):


        self.temp_dir = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp_dir.cleanup)

        self.database = (
            Path(self.temp_dir.name)
            / "integration.sqlite3"
        )

        copy_fixture(self, self.database, "0004")

        self.engine = create_engine(
            f"sqlite:///{self.database}"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(
            self.engine,
            "connect",
        )
        def enable_foreign_keys(
            connection,
            record,
        ):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        self.db = Session(
            self.engine,
            expire_on_commit=False,
        )

        self.addCleanup(self.db.close)

        self.assertEqual(
            self.db.execute(
                text(
                    "SELECT version_num "
                    "FROM alembic_version"
                )
            ).scalar_one(),
            "0004",
        )

        self.workspace = self.db.scalars(
            select(Workspace)
        ).one()

        self.score = self.db.scalars(
            select(ClipScore).where(
                ClipScore.scoring_stage == "final"
            )
        ).one()

        self.clip = self.db.get(
            ClipAsset,
            self.score.clip_asset_id,
        )

        self.assertIsNotNone(self.clip)

        self.policy = AutopilotPolicy(
            workspace_id=self.workspace.id,
        )

        self.db.add(self.policy)
        self.db.commit()

    def make_lifecycle(self, **overrides):

        values = {
            "clip_asset_id": self.clip.id,
            "policy_id": self.policy.id,
            "score_id": self.score.id,
        }

        values.update(overrides)

        lifecycle = ClipAutopilot(**values)

        self.db.add(lifecycle)
        self.db.flush()

        return lifecycle

    def make_event(self, lifecycle, **overrides):

        values = {
            "clip_autopilot_id": lifecycle.id,
            "previous_state": "awaiting_eligibility",
            "new_state": "blocked",
            "event": "eligibility_failed",
            "actor": "system",
            "state_version": 2,
            "reason": "Synthetic integration test",
            "event_metadata": {
                "synthetic": True,
            },
        }

        values.update(overrides)

        record = AutopilotEvent(**values)

        self.db.add(record)
        self.db.flush()

        return record

    def count(self, model):

        return self.db.scalar(
            select(func.count()).select_from(model)
        )

    def test_01_foreign_keys_enabled(self):

        enabled = self.db.execute(
            text("PRAGMA foreign_keys")
        ).scalar_one()

        self.assertEqual(enabled, 1)

    def test_02_existing_workspace_policy(self):

        self.assertEqual(
            self.policy.workspace_id,
            self.workspace.id,
        )

        self.assertTrue(self.policy.is_active)

    def test_03_existing_clip_lifecycle(self):

        lifecycle = self.make_lifecycle()

        self.assertEqual(
            lifecycle.clip_asset_id,
            self.clip.id,
        )

        self.assertEqual(
            lifecycle.state,
            "awaiting_eligibility",
        )

        self.assertEqual(
            lifecycle.state_version,
            1,
        )

    def test_04_existing_score_reference(self):

        lifecycle = self.make_lifecycle()

        score = self.db.get(
            ClipScore,
            lifecycle.score_id,
        )

        self.assertEqual(
            score.id,
            self.score.id,
        )

        self.assertEqual(
            score.clip_asset_id,
            lifecycle.clip_asset_id,
        )

    def test_05_policy_reference(self):

        lifecycle = self.make_lifecycle()

        policy = self.db.get(
            AutopilotPolicy,
            lifecycle.policy_id,
        )

        self.assertEqual(
            policy.id,
            self.policy.id,
        )

    def test_06_event_reference(self):

        lifecycle = self.make_lifecycle()

        record = self.make_event(lifecycle)

        self.assertEqual(
            record.clip_autopilot_id,
            lifecycle.id,
        )

    def test_07_unknown_workspace_rejected(self):

        self.db.add(
            AutopilotPolicy(
                workspace_id=str(uuid4()),
            )
        )

        with self.assertRaises(IntegrityError):

            self.db.flush()

        self.db.rollback()

    def test_08_unknown_clip_rejected(self):

        with self.assertRaises(IntegrityError):

            self.make_lifecycle(
                clip_asset_id=str(uuid4())
            )

        self.db.rollback()

    def test_09_unknown_policy_rejected(self):

        with self.assertRaises(IntegrityError):

            self.make_lifecycle(
                policy_id=str(uuid4())
            )

        self.db.rollback()

    def test_10_unknown_score_rejected(self):

        with self.assertRaises(IntegrityError):

            self.make_lifecycle(
                score_id=str(uuid4())
            )

        self.db.rollback()

    def test_11_duplicate_lifecycle_rejected(self):

        self.make_lifecycle()

        with self.assertRaises(IntegrityError):

            self.make_lifecycle()

        self.db.rollback()

    def test_12_multiple_active_policies_rejected(self):

        self.db.add(
            AutopilotPolicy(
                workspace_id=self.workspace.id,
                version=2,
                is_active=True,
            )
        )

        with self.assertRaises(IntegrityError):

            self.db.flush()

        self.db.rollback()

    def test_13_policy_version_history(self):

        self.db.add(
            AutopilotPolicy(
                workspace_id=self.workspace.id,
                version=2,
                is_active=False,
            )
        )

        self.db.commit()

        self.assertEqual(
            self.count(AutopilotPolicy),
            2,
        )

    def test_14_duplicate_policy_version(self):

        self.db.add(
            AutopilotPolicy(
                workspace_id=self.workspace.id,
                version=1,
                is_active=False,
            )
        )

        with self.assertRaises(IntegrityError):

            self.db.flush()

        self.db.rollback()

    def test_15_policy_deletion_restricted(self):

        self.make_lifecycle()

        self.db.commit()

        self.db.delete(self.policy)

        with self.assertRaises(IntegrityError):

            self.db.flush()

        self.db.rollback()

    def test_16_score_deletion_restricted(self):

        self.make_lifecycle()

        self.db.commit()

        self.db.delete(self.score)

        with self.assertRaises(IntegrityError):

            self.db.flush()

        self.db.rollback()

    def test_17_lifecycle_event_cascade(self):

        lifecycle = self.make_lifecycle()

        self.make_event(lifecycle)

        self.db.commit()

        self.db.delete(lifecycle)

        self.db.commit()

        self.assertEqual(
            self.count(AutopilotEvent),
            0,
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

        self.assertEqual(
            self.count(AutopilotPolicy),
            1,
        )

    def test_18_duplicate_event_version(self):

        lifecycle = self.make_lifecycle()

        self.make_event(lifecycle)

        with self.assertRaises(IntegrityError):

            self.make_event(lifecycle)

        self.db.rollback()

    def test_19_atomic_lifecycle_event_commit(self):

        lifecycle = self.make_lifecycle()

        lifecycle.state = "blocked"
        lifecycle.state_version = 2

        record = self.make_event(lifecycle)

        lifecycle_id = lifecycle.id
        event_id = record.id

        self.db.commit()

        with Session(self.engine) as reader:

            saved = reader.get(
                ClipAutopilot,
                lifecycle_id,
            )

            saved_event = reader.get(
                AutopilotEvent,
                event_id,
            )

            self.assertEqual(
                saved.state,
                saved_event.new_state,
            )

            self.assertEqual(
                saved.state_version,
                saved_event.state_version,
            )

    def test_20_atomic_transaction_rollback(self):

        lifecycle = self.make_lifecycle()

        self.db.commit()

        lifecycle_id = lifecycle.id

        lifecycle.state = "blocked"
        lifecycle.state_version = 2

        self.make_event(lifecycle)

        self.db.rollback()

        with Session(self.engine) as reader:

            saved = reader.get(
                ClipAutopilot,
                lifecycle_id,
            )

            self.assertEqual(
                saved.state,
                "awaiting_eligibility",
            )

            self.assertEqual(
                saved.state_version,
                1,
            )

            self.assertEqual(
                reader.scalar(
                    select(func.count())
                    .select_from(AutopilotEvent)
                ),
                0,
            )

    def test_21_review_deadline_persistence(self):

        lifecycle = self.make_lifecycle(
            state="pending_review",
            review_started_at=NOW,
            review_deadline_at=(
                NOW + timedelta(minutes=180)
            ),
            review_duration_minutes=180,
        )

        lifecycle_id = lifecycle.id

        self.db.commit()

        with Session(self.engine) as reader:

            saved = reader.get(
                ClipAutopilot,
                lifecycle_id,
            )

            self.assertEqual(
                saved.review_duration_minutes,
                180,
            )

            self.assertEqual(
                saved.review_deadline_at
                - saved.review_started_at,
                timedelta(minutes=180),
            )

    def test_22_invalid_deadline_rejected(self):

        with self.assertRaises(IntegrityError):

            self.make_lifecycle(
                state="pending_review",
                review_started_at=NOW,
                review_deadline_at=(
                    NOW - timedelta(minutes=1)
                ),
                review_duration_minutes=180,
            )

        self.db.rollback()

    def test_23_existing_review_status_unchanged(self):

        original_status = self.clip.review_status

        lifecycle = self.make_lifecycle()

        lifecycle.state = "blocked"
        lifecycle.state_version = 2

        self.make_event(lifecycle)

        self.db.commit()

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            original_status,
        )

    def test_24_existing_score_unchanged(self):

        original_status = (
            self.score.eligibility_status
        )

        self.make_lifecycle()

        self.db.commit()

        self.db.refresh(self.score)

        self.assertEqual(
            self.score.eligibility_status,
            original_status,
        )

    def test_25_database_integrity(self):

        lifecycle = self.make_lifecycle()

        lifecycle.state = "blocked"
        lifecycle.state_version = 2

        self.make_event(lifecycle)

        self.db.commit()

        self.assertEqual(
            self.db.execute(
                text("PRAGMA integrity_check")
            ).all(),
            [("ok",)],
        )

        self.assertEqual(
            self.db.execute(
                text("PRAGMA foreign_key_check")
            ).all(),
            [],
        )


if __name__ == "__main__":

    unittest.main()
