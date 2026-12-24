import unittest

from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.workspace import Workspace

from app.models.autopilot_policy import (
    AutopilotPolicy,
    default_configuration,
)

from app.services.autopilot_config import (
    get_default_autopilot_configuration,
)


class AutopilotPolicyModelTests(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, record):
            cursor = connection.cursor()

            try:
                cursor.execute(
                    "PRAGMA foreign_keys=ON"
                )
            finally:
                cursor.close()

        Workspace.__table__.create(self.engine)

        AutopilotPolicy.__table__.create(
            self.engine
        )

        self.db = Session(self.engine)

        self.addCleanup(self.db.close)

        self.workspace_id = str(uuid4())

        self.db.add(
            Workspace(
                id=self.workspace_id,
                name="Autopilot test workspace",
                slug="autopilot-test",
            )
        )

        self.db.commit()

    def create_policy(self, **overrides):

        values = {
            "workspace_id": self.workspace_id,
        }

        values.update(overrides)

        policy = AutopilotPolicy(**values)

        self.db.add(policy)
        self.db.commit()
        self.db.refresh(policy)

        return policy

    def assert_integrity_error(self, **values):

        with self.assertRaises(IntegrityError):
            self.create_policy(**values)

        self.db.rollback()

    def test_table_name(self):

        self.assertEqual(
            AutopilotPolicy.__tablename__,
            "autopilot_policies",
        )

    def test_default_policy_creation(self):

        policy = self.create_policy()

        self.assertIsNotNone(policy.id)

        self.assertEqual(
            policy.workspace_id,
            self.workspace_id,
        )

        self.assertEqual(policy.version, 1)
        self.assertTrue(policy.is_active)

        self.assertEqual(
            policy.name,
            "Default autopilot policy",
        )

    def test_default_configuration_matches_contract(self):

        policy = self.create_policy()

        expected = (
            get_default_autopilot_configuration()
            .to_dict()
        )

        self.assertEqual(
            policy.configuration,
            expected,
        )

    def test_confirmed_adaptive_review_windows(self):

        policy = self.create_policy()

        review = policy.configuration["review"]

        self.assertEqual(
            review["exceptional_score_threshold"],
            90.0,
        )

        self.assertEqual(
            review["high_score_threshold"],
            85.0,
        )

        self.assertEqual(
            review["exceptional_review_minutes"],
            30,
        )

        self.assertEqual(
            review["high_review_minutes"],
            60,
        )

        self.assertEqual(
            review["standard_review_minutes"],
            180,
        )

        self.assertEqual(
            review["maximum_review_minutes"],
            180,
        )

    def test_daily_clip_target(self):

        policy = self.create_policy()

        self.assertEqual(
            policy.configuration[
                "daily_unique_clip_target"
            ],
            50,
        )

    def test_mandatory_protections(self):

        policy = self.create_policy()

        configuration = policy.configuration

        for field in (
            "protect_rejected_clips",
            "protect_manually_held_clips",
            "revalidate_eligibility_at_deadline",
            "restart_recovery_enabled",
        ):
            with self.subTest(field=field):
                self.assertIs(
                    configuration[field],
                    True,
                )

        self.assertIs(
            configuration["bypass_missing_evidence"],
            False,
        )

    def test_default_configuration_is_independent(self):

        first = default_configuration()
        second = default_configuration()

        first["review"][
            "exceptional_review_minutes"
        ] = 99

        self.assertEqual(
            second["review"][
                "exceptional_review_minutes"
            ],
            30,
        )

    def test_timestamps_created(self):

        policy = self.create_policy()

        self.assertIsNotNone(policy.created_at)
        self.assertIsNotNone(policy.updated_at)

    def test_duplicate_workspace_version_rejected(self):

        self.create_policy()

        self.assert_integrity_error(
            version=1,
            is_active=False,
        )

    def test_multiple_active_policies_rejected(self):

        self.create_policy()

        self.assert_integrity_error(
            version=2,
            is_active=True,
        )

    def test_inactive_historical_policy_allowed(self):

        first = self.create_policy()

        second = self.create_policy(
            version=2,
            is_active=False,
        )

        self.assertTrue(first.is_active)
        self.assertFalse(second.is_active)

    def test_policy_version_switch(self):

        first = self.create_policy()

        first.is_active = False

        self.db.flush()

        second = self.create_policy(
            version=2,
            is_active=True,
        )

        active = self.db.scalars(
            select(AutopilotPolicy).where(
                AutopilotPolicy.workspace_id
                == self.workspace_id,
                AutopilotPolicy.is_active.is_(True),
            )
        ).all()

        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].id, second.id)

        self.assertFalse(first.is_active)

    def test_invalid_versions_rejected(self):

        for version in (0, -1, -100):

            with self.subTest(version=version):

                self.assert_integrity_error(
                    version=version,
                )

    def test_unknown_workspace_rejected(self):

        self.assert_integrity_error(
            workspace_id=str(uuid4()),
        )

    def test_null_workspace_rejected(self):

        self.assert_integrity_error(
            workspace_id=None,
        )

    def test_null_configuration_rejected(self):

        self.assert_integrity_error(
            configuration=None,
        )

    def test_separate_workspace_active_policies(self):

        first = self.create_policy()

        other_id = str(uuid4())

        self.db.add(
            Workspace(
                id=other_id,
                name="Second workspace",
                slug="second-workspace",
            )
        )

        self.db.commit()

        second = self.create_policy(
            workspace_id=other_id,
        )

        self.assertTrue(first.is_active)
        self.assertTrue(second.is_active)

        self.assertNotEqual(
            first.workspace_id,
            second.workspace_id,
        )

    def test_configuration_persists_across_sessions(self):

        policy = self.create_policy()

        policy_id = policy.id

        with Session(self.engine) as other:

            stored = other.get(
                AutopilotPolicy,
                policy_id,
            )

            self.assertEqual(
                stored.configuration,
                default_configuration(),
            )

    def test_workspace_delete_cascades_policy(self):

        self.create_policy()

        self.db.execute(
            Workspace.__table__.delete().where(
                Workspace.id == self.workspace_id
            )
        )

        self.db.commit()

        count = self.db.scalar(
            select(func.count()).select_from(
                AutopilotPolicy
            )
        )

        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
