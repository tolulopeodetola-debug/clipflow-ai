import unittest

from uuid import uuid4

from sqlalchemy import (
    Column,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    func,
    select,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.autopilot_policy import AutopilotPolicy
from app.models.clip_autopilot import ClipAutopilot
from app.models.autopilot_event import AutopilotEvent

from app.services.autopilot_contracts import (
    AutopilotState as S,
    TransitionActor as A,
    TransitionEvent as E,
    TRANSITION_RULES,
)


class AutopilotEventModelTests(unittest.TestCase):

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

        for model in (
            AutopilotPolicy,
            ClipAutopilot,
            AutopilotEvent,
        ):

            model.__table__.create(
                self.engine
            )

        self.db = Session(self.engine)
        self.addCleanup(self.db.close)

        self.workspace_id = str(uuid4())
        self.clip_id = str(uuid4())

        for name, identifier in (
            ("workspaces", self.workspace_id),
            ("clip_assets", self.clip_id),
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
        self.db.flush()

        lifecycle = ClipAutopilot(
            clip_asset_id=self.clip_id,
            policy_id=policy.id,
        )

        self.db.add(lifecycle)
        self.db.commit()

        self.lifecycle_id = lifecycle.id

    def create_event(self, **overrides):

        values = {
            "clip_autopilot_id": self.lifecycle_id,
            "previous_state": S.AWAITING_ELIGIBILITY.value,
            "new_state": S.PENDING_REVIEW.value,
            "event": E.ELIGIBILITY_PASSED.value,
            "actor": A.SYSTEM.value,
            "state_version": 2,
        }

        values.update(overrides)

        row = AutopilotEvent(**values)

        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)

        return row

    def assert_rejected(self, **values):

        with self.assertRaises(IntegrityError):
            self.create_event(**values)

        self.db.rollback()

    def test_table_name(self):

        self.assertEqual(
            AutopilotEvent.__tablename__,
            "autopilot_events",
        )

    def test_event_creation(self):

        row = self.create_event()

        self.assertIsNotNone(row.id)
        self.assertIsNotNone(row.created_at)

        self.assertEqual(
            row.clip_autopilot_id,
            self.lifecycle_id,
        )

        self.assertEqual(row.state_version, 2)

    def test_default_metadata(self):

        row = self.create_event()

        self.assertEqual(
            row.event_metadata,
            {},
        )

    def test_metadata_persistence(self):

        payload = {
            "overall_score": 95,
            "review_duration_minutes": 30,
            "eligibility_status": "eligible",
        }

        row = self.create_event(
            event_metadata=payload,
        )

        self.assertEqual(
            row.event_metadata,
            payload,
        )

    def test_reason_persistence(self):

        row = self.create_event(
            reason="Eligibility checks passed",
        )

        self.assertEqual(
            row.reason,
            "Eligibility checks passed",
        )

    def test_null_metadata_rejected(self):

        self.assert_rejected(
            event_metadata=None
        )

    def test_unknown_lifecycle_rejected(self):

        self.assert_rejected(
            clip_autopilot_id=str(uuid4())
        )

    def test_null_lifecycle_rejected(self):

        self.assert_rejected(
            clip_autopilot_id=None
        )

    def test_invalid_previous_state(self):

        self.assert_rejected(
            previous_state="unknown"
        )

    def test_invalid_new_state(self):

        self.assert_rejected(
            new_state="published"
        )

    def test_invalid_actor(self):

        self.assert_rejected(
            actor="external"
        )

    def test_invalid_event(self):

        self.assert_rejected(
            event="publish_now"
        )

    def test_invalid_state_version(self):

        for version in (-1, 0, 1):

            with self.subTest(version=version):

                self.assert_rejected(
                    state_version=version
                )

    def test_null_state_version(self):

        self.assert_rejected(
            state_version=None
        )

    def test_duplicate_version_rejected(self):

        self.create_event()

        self.assert_rejected()

    def test_different_versions_allowed(self):

        first = self.create_event()

        second = self.create_event(
            previous_state=S.PENDING_REVIEW.value,
            new_state=S.APPROVED.value,
            event=E.AUTOMATIC_APPROVE.value,
            actor=A.AUTOMATION.value,
            state_version=3,
        )

        self.assertNotEqual(
            first.id,
            second.id,
        )

    def test_automatic_approval_event(self):

        row = self.create_event(
            previous_state=S.PENDING_REVIEW.value,
            new_state=S.APPROVED.value,
            event=E.AUTOMATIC_APPROVE.value,
            actor=A.AUTOMATION.value,
        )

        self.assertEqual(
            row.actor,
            "automation",
        )

    def test_human_hold_event(self):

        row = self.create_event(
            previous_state=S.PENDING_REVIEW.value,
            new_state=S.HELD.value,
            event=E.HUMAN_HOLD.value,
            actor=A.HUMAN.value,
            reason="Manual review requested",
        )

        self.assertEqual(
            row.new_state,
            S.HELD.value,
        )

    def test_human_release_event(self):

        row = self.create_event(
            previous_state=S.HELD.value,
            new_state=S.AWAITING_ELIGIBILITY.value,
            event=E.HUMAN_RELEASE.value,
            actor=A.HUMAN.value,
        )

        self.assertEqual(
            row.new_state,
            S.AWAITING_ELIGIBILITY.value,
        )

    def test_automation_cannot_release_hold(self):

        self.assert_rejected(
            previous_state=S.HELD.value,
            new_state=S.AWAITING_ELIGIBILITY.value,
            event=E.HUMAN_RELEASE.value,
            actor=A.AUTOMATION.value,
        )

    def test_rejected_clip_cannot_auto_approve(self):

        self.assert_rejected(
            previous_state=S.REJECTED.value,
            new_state=S.APPROVED.value,
            event=E.AUTOMATIC_APPROVE.value,
            actor=A.AUTOMATION.value,
        )

    def test_wrong_target_state_rejected(self):

        self.assert_rejected(
            new_state=S.APPROVED.value,
        )

    def test_noop_handoff_event_rejected(self):

        self.assert_rejected(
            previous_state=S.QUEUED.value,
            new_state=S.QUEUED.value,
            event=E.HANDOFF_COMPLETED.value,
            actor=A.SYSTEM.value,
        )

    def test_noop_blocked_event_rejected(self):

        self.assert_rejected(
            previous_state=S.BLOCKED.value,
            new_state=S.BLOCKED.value,
            event=E.ELIGIBILITY_FAILED.value,
            actor=A.SYSTEM.value,
        )

    def test_every_state_changing_rule_supported(self):

        version = 2

        for event_type, rule in TRANSITION_RULES.items():

            actor, allowed_states, target = rule

            for previous in allowed_states:

                if previous == target:
                    continue

                with self.subTest(
                    event=event_type,
                    previous=previous,
                ):

                    row = self.create_event(
                        previous_state=previous.value,
                        new_state=target.value,
                        event=event_type.value,
                        actor=actor.value,
                        state_version=version,
                    )

                    self.assertEqual(
                        row.new_state,
                        target.value,
                    )

                    version += 1

    def test_every_wrong_actor_rejected(self):

        for event_type, rule in TRANSITION_RULES.items():

            expected_actor, allowed_states, target = rule

            previous = next(
                state
                for state in allowed_states
                if state != target
            )

            for actor in A:

                if actor == expected_actor:
                    continue

                with self.subTest(
                    event=event_type,
                    actor=actor,
                ):

                    self.assert_rejected(
                        previous_state=previous.value,
                        new_state=target.value,
                        event=event_type.value,
                        actor=actor.value,
                    )

    def test_event_persists_across_sessions(self):

        row = self.create_event()

        row_id = row.id

        with Session(self.engine) as other:

            stored = other.get(
                AutopilotEvent,
                row_id,
            )

            self.assertEqual(
                stored.event,
                E.ELIGIBILITY_PASSED.value,
            )

    def test_history_ordered_by_version(self):

        self.create_event(
            state_version=2
        )

        self.create_event(
            previous_state=S.PENDING_REVIEW.value,
            new_state=S.APPROVED.value,
            event=E.HUMAN_APPROVE.value,
            actor=A.HUMAN.value,
            state_version=3,
        )

        rows = self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == self.lifecycle_id
            )
            .order_by(
                AutopilotEvent.state_version.asc()
            )
        ).all()

        self.assertEqual(
            [row.state_version for row in rows],
            [2, 3],
        )

    def test_lifecycle_delete_cascades_events(self):

        self.create_event()

        self.db.execute(
            ClipAutopilot.__table__.delete().where(
                ClipAutopilot.id == self.lifecycle_id
            )
        )

        self.db.commit()

        count = self.db.scalar(
            select(func.count()).select_from(
                AutopilotEvent
            )
        )

        self.assertEqual(count, 0)

    def test_clip_delete_cascades_event_history(self):

        self.create_event()

        table = self.parents["clip_assets"]

        self.db.execute(
            table.delete().where(
                table.c.id == self.clip_id
            )
        )

        self.db.commit()

        count = self.db.scalar(
            select(func.count()).select_from(
                AutopilotEvent
            )
        )

        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
