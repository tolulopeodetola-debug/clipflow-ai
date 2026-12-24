import unittest

from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.orm import Session

from app.db.base import Base

from app.models import (
    Workspace,
    ScoringPolicy,
)

from app.services.scoring_policy_service import (
    ensure_default_policy,
    get_active_policy,
    get_policy_snapshot,
    ScoringPolicyError,
    ScoringPolicyIntegrityError,
    ScoringWorkspaceNotFoundError,
)

from app.services.scoring_config import (
    get_default_scoring_configuration,
)


class ScoringPolicyInitializationTests(
    unittest.TestCase
):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        @event.listens_for(
            self.engine,
            "connect",
        )
        def configure_sqlite(
            connection,
            record,
        ):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

            connection.isolation_level = None

        @event.listens_for(
            self.engine,
            "begin",
        )
        def begin_transaction(connection):

            connection.exec_driver_sql(
                "BEGIN"
            )

        Base.metadata.create_all(
            self.engine
        )

        self.db = Session(
            self.engine,
            expire_on_commit=False,
        )

        self.workspace = Workspace(
            name="Primary workspace",
            slug="primary-workspace",
        )

        self.other_workspace = Workspace(
            name="Secondary workspace",
            slug="secondary-workspace",
        )

        self.db.add_all([
            self.workspace,
            self.other_workspace,
        ])

        self.db.commit()

    def tearDown(self):

        self.db.close()

        self.engine.dispose()

    def count_policies(self):

        return self.db.scalar(
            select(func.count())
            .select_from(ScoringPolicy)
        )

    def test_create_default_policy(self):

        policy = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        self.assertIsNotNone(policy.id)

        self.assertEqual(
            policy.version,
            1,
        )

        self.assertTrue(
            policy.is_active
        )

        self.assertEqual(
            policy.workspace_id,
            self.workspace.id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_default_configuration_matches(self):

        policy = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        defaults = (
            get_default_scoring_configuration()
        )

        self.assertEqual(
            policy.weights,
            defaults.weights,
        )

        self.assertEqual(
            policy.thresholds,
            defaults.thresholds,
        )

        self.assertEqual(
            policy.minimum_overall_score,
            defaults.minimum_overall_score,
        )

        self.assertEqual(
            policy.minimum_confidence,
            defaults.minimum_confidence,
        )

    def test_initialization_is_idempotent(self):

        first = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        self.db.commit()

        second = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            first.id,
            second.id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_multiple_calls_before_commit(self):

        first = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        second = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            first.id,
            second.id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_existing_custom_policy_preserved(self):

        policy = ScoringPolicy(
            workspace_id=self.workspace.id,
            name="Custom policy",
            version=3,
            minimum_overall_score=92,
            minimum_confidence=85,
            is_active=True,
        )

        self.db.add(policy)

        self.db.commit()

        result = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            result.id,
            policy.id,
        )

        self.assertEqual(
            result.minimum_overall_score,
            92,
        )

        self.assertEqual(
            result.minimum_confidence,
            85,
        )

        self.assertEqual(
            result.version,
            3,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_workspace_isolation(self):

        first = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        second = ensure_default_policy(
            self.db,
            self.other_workspace.id,
        )

        self.assertNotEqual(
            first.id,
            second.id,
        )

        self.assertNotEqual(
            first.workspace_id,
            second.workspace_id,
        )

        self.assertEqual(
            self.count_policies(),
            2,
        )

    def test_missing_workspace_rejected(self):

        with self.assertRaises(
            ScoringWorkspaceNotFoundError
        ):

            ensure_default_policy(
                self.db,
                str(uuid4()),
            )

        self.assertEqual(
            self.count_policies(),
            0,
        )

    def test_invalid_workspace_id_rejected(self):

        with self.assertRaises(
            ScoringPolicyError
        ):

            ensure_default_policy(
                self.db,
                "invalid-id",
            )

        self.assertEqual(
            self.count_policies(),
            0,
        )

    def test_inactive_history_not_overwritten(self):

        historical = ScoringPolicy(
            workspace_id=self.workspace.id,
            version=1,
            is_active=False,
        )

        self.db.add(historical)

        self.db.commit()

        with self.assertRaises(
            ScoringPolicyIntegrityError
        ):

            ensure_default_policy(
                self.db,
                self.workspace.id,
            )

        self.assertEqual(
            self.count_policies(),
            1,
        )

        self.assertFalse(
            historical.is_active
        )

    def test_invalid_active_policy_not_reset(self):

        policy = ScoringPolicy(
            workspace_id=self.workspace.id,
            weights={"engagement": 100},
            is_active=True,
        )

        self.db.add(policy)

        self.db.commit()

        with self.assertRaises(
            ScoringPolicyIntegrityError
        ):

            ensure_default_policy(
                self.db,
                self.workspace.id,
            )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_initialization_can_be_rolled_back(self):

        workspace_id = self.workspace.id

        ensure_default_policy(
            self.db,
            workspace_id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

        self.db.rollback()

        self.assertEqual(
            self.count_policies(),
            0,
        )

    def test_policy_persists_after_commit(self):

        policy = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        policy_id = policy.id

        workspace_id = self.workspace.id

        self.db.commit()

        self.db.close()

        with Session(self.engine) as new_db:

            restored = get_active_policy(
                new_db,
                workspace_id,
            )

            self.assertEqual(
                restored.id,
                policy_id,
            )

    def test_initialized_policy_snapshot(self):

        policy = ensure_default_policy(
            self.db,
            self.workspace.id,
        )

        snapshot = get_policy_snapshot(
            policy
        )

        self.assertEqual(
            snapshot["policy_id"],
            policy.id,
        )

        self.assertEqual(
            snapshot["version"],
            1,
        )

        self.assertEqual(
            sum(snapshot["weights"].values()),
            100,
        )

        self.assertEqual(
            snapshot["minimum_overall_score"],
            80,
        )

        self.assertEqual(
            snapshot["minimum_confidence"],
            70,
        )


if __name__ == "__main__":

    unittest.main()
