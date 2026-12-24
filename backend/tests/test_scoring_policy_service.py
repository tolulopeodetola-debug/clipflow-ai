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
    ScoringPolicyError,
    ScoringPolicyNotFoundError,
    ScoringWorkspaceNotFoundError,
    ScoringPolicyIntegrityError,
    normalize_identifier,
    require_workspace,
    get_policy_configuration,
    serialize_policy,
    get_policy_snapshot,
    get_active_policy,
    get_policy,
    list_policies,
)


class ScoringPolicyServiceTests(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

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

        self.policy = ScoringPolicy(
            workspace_id=self.workspace.id,
            name="Default scoring policy",
            version=1,
            is_active=True,
        )

        self.db.add(self.policy)

        self.db.commit()

    def tearDown(self):

        self.db.close()

        self.engine.dispose()

    def create_historical_policy(
        self,
        version=2,
    ):

        policy = ScoringPolicy(
            workspace_id=self.workspace.id,
            name=f"Historical policy {version}",
            version=version,
            is_active=False,
        )

        self.db.add(policy)

        self.db.commit()

        return policy

    def test_valid_identifier(self):

        identifier = str(uuid4())

        self.assertEqual(
            normalize_identifier(
                identifier,
                "test",
            ),
            identifier,
        )

    def test_invalid_identifier(self):

        for value in [
            None,
            "",
            "invalid",
            123,
            True,
            [],
        ]:

            with self.subTest(value=value):

                with self.assertRaises(
                    ScoringPolicyError
                ):

                    normalize_identifier(
                        value,
                        "test",
                    )

    def test_existing_workspace(self):

        result = require_workspace(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            result.id,
            self.workspace.id,
        )

    def test_missing_workspace(self):

        with self.assertRaises(
            ScoringWorkspaceNotFoundError
        ):

            require_workspace(
                self.db,
                str(uuid4()),
            )

    def test_get_active_policy(self):

        result = get_active_policy(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            result.id,
            self.policy.id,
        )

    def test_missing_active_policy(self):

        with self.assertRaises(
            ScoringPolicyNotFoundError
        ):

            get_active_policy(
                self.db,
                self.other_workspace.id,
            )

    def test_inactive_policy_not_selected(self):

        self.create_historical_policy()

        result = get_active_policy(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            result.id,
            self.policy.id,
        )

    def test_get_policy_by_id(self):

        result = get_policy(
            self.db,
            self.workspace.id,
            self.policy.id,
        )

        self.assertEqual(
            result.id,
            self.policy.id,
        )

    def test_missing_policy(self):

        with self.assertRaises(
            ScoringPolicyNotFoundError
        ):

            get_policy(
                self.db,
                self.workspace.id,
                str(uuid4()),
            )

    def test_cross_workspace_policy_blocked(self):

        with self.assertRaises(
            ScoringPolicyNotFoundError
        ):

            get_policy(
                self.db,
                self.other_workspace.id,
                self.policy.id,
            )

    def test_historical_policy_retrievable(self):

        historical = (
            self.create_historical_policy()
        )

        result = get_policy(
            self.db,
            self.workspace.id,
            historical.id,
        )

        self.assertFalse(
            result.is_active
        )

    def test_policy_history_order(self):

        self.create_historical_policy(2)
        self.create_historical_policy(3)

        result = list_policies(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            [policy.version for policy in result],
            [3, 2, 1],
        )

    def test_empty_policy_history(self):

        result = list_policies(
            self.db,
            self.other_workspace.id,
        )

        self.assertEqual(
            result,
            [],
        )

    def test_policy_history_workspace_isolation(self):

        other_policy = ScoringPolicy(
            workspace_id=self.other_workspace.id,
        )

        self.db.add(other_policy)

        self.db.commit()

        result = list_policies(
            self.db,
            self.workspace.id,
        )

        self.assertEqual(
            len(result),
            1,
        )

        self.assertEqual(
            result[0].id,
            self.policy.id,
        )

    def test_policy_configuration(self):

        configuration = (
            get_policy_configuration(
                self.policy
            )
        )

        self.assertEqual(
            sum(configuration.weights.values()),
            100,
        )

        self.assertEqual(
            configuration.minimum_overall_score,
            80,
        )

    def test_invalid_stored_configuration(self):

        self.policy.weights = {
            "engagement": 100,
        }

        self.db.commit()

        with self.assertRaises(
            ScoringPolicyIntegrityError
        ):

            get_active_policy(
                self.db,
                self.workspace.id,
            )

    def test_policy_serialization(self):

        result = serialize_policy(
            self.policy
        )

        self.assertEqual(
            result["policy_id"],
            self.policy.id,
        )

        self.assertEqual(
            result["workspace_id"],
            self.workspace.id,
        )

        self.assertEqual(
            result["version"],
            1,
        )

        self.assertTrue(
            result["is_active"]
        )

        self.assertIsNotNone(
            result["created_at"]
        )

        self.assertIsNotNone(
            result["updated_at"]
        )

    def test_serialized_policy_independent(self):

        result = serialize_policy(
            self.policy
        )

        result["weights"]["engagement"] = 999

        self.assertEqual(
            self.policy.weights["engagement"],
            20,
        )

    def test_policy_snapshot(self):

        snapshot = get_policy_snapshot(
            self.policy
        )

        self.assertEqual(
            snapshot["policy_id"],
            self.policy.id,
        )

        self.assertEqual(
            snapshot["version"],
            1,
        )

        self.assertEqual(
            snapshot["minimum_confidence"],
            70,
        )

        self.assertEqual(
            sum(snapshot["weights"].values()),
            100,
        )

    def test_snapshot_independent(self):

        snapshot = get_policy_snapshot(
            self.policy
        )

        snapshot["thresholds"]["hook"] = 999

        self.assertEqual(
            self.policy.thresholds["hook"],
            80,
        )

    def test_snapshot_excludes_mutable_status(self):

        snapshot = get_policy_snapshot(
            self.policy
        )

        self.assertNotIn(
            "is_active",
            snapshot,
        )

        self.assertNotIn(
            "updated_at",
            snapshot,
        )

    def test_read_operations_do_not_create_policies(self):

        before = self.db.scalar(
            select(func.count())
            .select_from(ScoringPolicy)
        )

        get_active_policy(
            self.db,
            self.workspace.id,
        )

        get_policy(
            self.db,
            self.workspace.id,
            self.policy.id,
        )

        list_policies(
            self.db,
            self.workspace.id,
        )

        after = self.db.scalar(
            select(func.count())
            .select_from(ScoringPolicy)
        )

        self.assertEqual(
            before,
            after,
        )

        self.assertFalse(
            self.db.new
        )

        self.assertFalse(
            self.db.dirty
        )

        self.assertFalse(
            self.db.deleted
        )


if __name__ == "__main__":

    unittest.main()
