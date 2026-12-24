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
    select,
    func,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.autopilot_policy import AutopilotPolicy
from app.models.clip_autopilot import ClipAutopilot

from app.services.autopilot_contracts import (
    AutopilotState as S,
)


class ClipAutopilotModelTests(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, record):
            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        # Minimal parent tables for isolated constraint tests.
        # Full application schema tests follow in Step 11.2F.

        metadata = MetaData()

        self.parents = {}

        for name in (
            "workspaces",
            "clip_assets",
            "clip_scores",
        ):

            self.parents[name] = Table(
                name,
                metadata,
                Column(
                    "id",
                    String(36),
                    primary_key=True,
                ),
            )

        metadata.create_all(self.engine)

        AutopilotPolicy.__table__.create(
            self.engine
        )

        ClipAutopilot.__table__.create(
            self.engine
        )

        self.db = Session(self.engine)
        self.addCleanup(self.db.close)

        self.workspace_id = str(uuid4())
        self.clip_id = str(uuid4())
        self.score_id = str(uuid4())

        for name, identifier in (
            ("workspaces", self.workspace_id),
            ("clip_assets", self.clip_id),
            ("clip_scores", self.score_id),
        ):

            self.db.execute(
                self.parents[name].insert().values(
                    id=identifier
                )
            )

        policy = AutopilotPolicy(
            workspace_id=self.workspace_id,
        )

        self.db.add(policy)
        self.db.commit()

        self.policy_id = policy.id

        self.now = datetime(
            2026, 12, 6, 10, 0,
            tzinfo=timezone.utc,
        )

    def create_lifecycle(self, **overrides):

        values = {
            "clip_asset_id": self.clip_id,
            "policy_id": self.policy_id,
        }

        values.update(overrides)

        lifecycle = ClipAutopilot(**values)

        self.db.add(lifecycle)
        self.db.commit()
        self.db.refresh(lifecycle)

        return lifecycle

    def assert_rejected(self, **values):

        with self.assertRaises(IntegrityError):
            self.create_lifecycle(**values)

        self.db.rollback()

    def window_values(self):

        return {
            "score_id": self.score_id,
            "review_started_at": self.now,
            "review_deadline_at": (
                self.now + timedelta(minutes=30)
            ),
            "review_duration_minutes": 30,
        }

    def approval_values(self):

        return {
            "approval_origin": "human",
            "approved_at": self.now,
        }

    def test_table_name(self):

        self.assertEqual(
            ClipAutopilot.__tablename__,
            "clip_autopilots",
        )

    def test_default_lifecycle(self):

        row = self.create_lifecycle()

        self.assertEqual(
            row.state,
            S.AWAITING_ELIGIBILITY.value,
        )

        self.assertEqual(row.state_version, 1)
        self.assertFalse(row.human_hold_active)
        self.assertEqual(row.blockers, [])
        self.assertIsNone(row.score_id)
        self.assertIsNone(row.review_deadline_at)
        self.assertIsNone(row.approval_origin)
        self.assertIsNone(row.handoff_at)

    def test_identifiers_and_timestamps(self):

        row = self.create_lifecycle()

        self.assertIsNotNone(row.id)
        self.assertIsNotNone(row.created_at)
        self.assertIsNotNone(row.updated_at)

        self.assertEqual(
            row.clip_asset_id,
            self.clip_id,
        )

        self.assertEqual(
            row.policy_id,
            self.policy_id,
        )

    def test_duplicate_lifecycle_rejected(self):

        self.create_lifecycle()
        self.assert_rejected()

    def test_unknown_clip_rejected(self):

        self.assert_rejected(
            clip_asset_id=str(uuid4())
        )

    def test_unknown_policy_rejected(self):

        self.assert_rejected(
            policy_id=str(uuid4())
        )

    def test_unknown_score_rejected(self):

        self.assert_rejected(
            score_id=str(uuid4())
        )

    def test_null_clip_rejected(self):

        self.assert_rejected(
            clip_asset_id=None
        )

    def test_null_policy_rejected(self):

        self.assert_rejected(
            policy_id=None
        )

    def test_invalid_state_rejected(self):

        self.assert_rejected(
            state="published"
        )

    def test_invalid_state_versions(self):

        for version in (0, -1, -100):

            with self.subTest(version=version):

                self.assert_rejected(
                    state_version=version
                )

    def test_pending_review_persists(self):

        row = self.create_lifecycle(
            state=S.PENDING_REVIEW.value,
            **self.window_values(),
        )

        self.assertEqual(
            row.review_duration_minutes,
            30,
        )

        self.assertEqual(
            row.score_id,
            self.score_id,
        )

        self.assertEqual(
            row.review_deadline_at.replace(
                tzinfo=timezone.utc
            ),
            self.now + timedelta(minutes=30),
        )

    def test_pending_review_requires_window(self):

        self.assert_rejected(
            state=S.PENDING_REVIEW.value,
            score_id=self.score_id,
        )

    def test_pending_review_requires_score(self):

        values = self.window_values()
        values["score_id"] = None

        self.assert_rejected(
            state=S.PENDING_REVIEW.value,
            **values,
        )

    def test_invalid_review_durations(self):

        for duration in (0, -1, 181):

            with self.subTest(duration=duration):

                values = self.window_values()

                values[
                    "review_duration_minutes"
                ] = duration

                self.assert_rejected(**values)

    def test_partial_review_window_rejected(self):

        for field in (
            "review_started_at",
            "review_deadline_at",
            "review_duration_minutes",
        ):

            with self.subTest(field=field):

                values = self.window_values()
                values[field] = None

                self.assert_rejected(**values)

    def test_invalid_deadline_order(self):

        for deadline in (
            self.now,
            self.now - timedelta(minutes=1),
        ):

            with self.subTest(deadline=deadline):

                values = self.window_values()

                values[
                    "review_deadline_at"
                ] = deadline

                self.assert_rejected(**values)

    def test_maximum_review_duration(self):

        values = self.window_values()

        values["review_duration_minutes"] = 180

        values["review_deadline_at"] = (
            self.now + timedelta(minutes=180)
        )

        row = self.create_lifecycle(
            state=S.PENDING_REVIEW.value,
            **values,
        )

        self.assertEqual(
            row.review_duration_minutes,
            180,
        )

    def test_blocked_lifecycle(self):

        row = self.create_lifecycle(
            state=S.BLOCKED.value,
            blockers=[
                "missing_scoring_evidence"
            ],
        )

        self.assertEqual(
            row.blockers,
            ["missing_scoring_evidence"],
        )

    def test_null_blockers_rejected(self):

        self.assert_rejected(
            blockers=None
        )

    def test_manual_hold_persists(self):

        row = self.create_lifecycle(
            state=S.HELD.value,
            human_hold_active=True,
            held_at=self.now,
            hold_reason="Manual inspection required",
        )

        self.assertTrue(row.human_hold_active)
        self.assertIsNotNone(row.held_at)

        self.assertEqual(
            row.hold_reason,
            "Manual inspection required",
        )

    def test_held_state_requires_active_hold(self):

        self.assert_rejected(
            state=S.HELD.value,
            held_at=self.now,
        )

    def test_held_state_requires_timestamp(self):

        self.assert_rejected(
            state=S.HELD.value,
            human_hold_active=True,
        )

    def test_hold_flag_requires_held_state(self):

        self.assert_rejected(
            state=S.PENDING_REVIEW.value,
            human_hold_active=True,
            held_at=self.now,
            **self.window_values(),
        )

    def test_rejected_lifecycle(self):

        row = self.create_lifecycle(
            state=S.REJECTED.value,
        )

        self.assertEqual(
            row.state,
            S.REJECTED.value,
        )

    def test_human_approval_persists(self):

        row = self.create_lifecycle(
            state=S.APPROVED.value,
            **self.approval_values(),
        )

        self.assertEqual(
            row.approval_origin,
            "human",
        )

    def test_automatic_approval_persists(self):

        row = self.create_lifecycle(
            state=S.APPROVED.value,
            approval_origin="automation",
            approved_at=self.now,
            **self.window_values(),
        )

        self.assertEqual(
            row.approval_origin,
            "automation",
        )

    def test_invalid_approval_origin(self):

        self.assert_rejected(
            approval_origin="unknown",
            approved_at=self.now,
        )

    def test_incomplete_approval_pair(self):

        for values in (
            {"approval_origin": "human"},
            {"approved_at": self.now},
        ):

            with self.subTest(values=values):

                self.assert_rejected(**values)

    def test_approved_state_requires_approval(self):

        for state in (
            S.APPROVED,
            S.HANDOFF_PENDING,
            S.QUEUED,
        ):

            with self.subTest(state=state):

                self.assert_rejected(
                    state=state.value
                )

    def test_handoff_pending_persists(self):

        row = self.create_lifecycle(
            state=S.HANDOFF_PENDING.value,
            **self.approval_values(),
        )

        self.assertIsNone(row.handoff_at)

    def test_queued_lifecycle(self):

        row = self.create_lifecycle(
            state=S.QUEUED.value,
            handoff_at=self.now,
            **self.approval_values(),
        )

        self.assertIsNotNone(row.handoff_at)

    def test_queued_requires_handoff_timestamp(self):

        self.assert_rejected(
            state=S.QUEUED.value,
            **self.approval_values(),
        )

    def test_nonqueued_cannot_have_handoff_timestamp(self):

        self.assert_rejected(
            state=S.APPROVED.value,
            handoff_at=self.now,
            **self.approval_values(),
        )

    def test_persists_across_sessions(self):

        row = self.create_lifecycle(
            state=S.PENDING_REVIEW.value,
            **self.window_values(),
        )

        row_id = row.id

        with Session(self.engine) as other:

            stored = other.get(
                ClipAutopilot,
                row_id,
            )

            self.assertEqual(
                stored.state,
                S.PENDING_REVIEW.value,
            )

            self.assertEqual(
                stored.review_duration_minutes,
                30,
            )

    def test_clip_deletion_cascades_lifecycle(self):

        self.create_lifecycle()

        table = self.parents["clip_assets"]

        self.db.execute(
            table.delete().where(
                table.c.id == self.clip_id
            )
        )

        self.db.commit()

        count = self.db.scalar(
            select(func.count()).select_from(
                ClipAutopilot
            )
        )

        self.assertEqual(count, 0)

    def test_referenced_policy_deletion_rejected(self):

        self.create_lifecycle()

        with self.assertRaises(IntegrityError):

            self.db.execute(
                AutopilotPolicy.__table__.delete().where(
                    AutopilotPolicy.id == self.policy_id
                )
            )

            self.db.commit()

        self.db.rollback()

    def test_referenced_score_deletion_rejected(self):

        self.create_lifecycle(
            score_id=self.score_id,
        )

        table = self.parents["clip_scores"]

        with self.assertRaises(IntegrityError):

            self.db.execute(
                table.delete().where(
                    table.c.id == self.score_id
                )
            )

            self.db.commit()

        self.db.rollback()


if __name__ == "__main__":
    unittest.main()
