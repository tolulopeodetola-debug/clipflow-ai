import unittest

from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.db.base import Base

from app.models import (
    Workspace,
    ScoringPolicy,
)

from app.services.scoring_config import (
    ScoringConfigurationError,
)

from app.services.scoring_policy_service import (
    ensure_default_policy,
    update_scoring_policy,
    get_active_policy,
    get_policy,
    get_policy_snapshot,
    list_policies,
    ScoringPolicyError,
    ScoringPolicyConflictError,
    ScoringPolicyNotFoundError,
    ScoringWorkspaceNotFoundError,
)


class ScoringPolicyVersioningTests(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        @event.listens_for(
            self.engine,
            "connect",
        )
        def configure_sqlite(connection, record):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

            connection.isolation_level = None

        @event.listens_for(
            self.engine,
            "begin",
        )
        def begin_transaction(connection):

            connection.exec_driver_sql("BEGIN")

        Base.metadata.create_all(self.engine)

        self.db = Session(
            self.engine,
            expire_on_commit=False,
        )

        workspace = Workspace(
            name="Primary workspace",
            slug="primary-workspace",
        )

        other_workspace = Workspace(
            name="Secondary workspace",
            slug="secondary-workspace",
        )

        empty_workspace = Workspace(
            name="Empty workspace",
            slug="empty-workspace",
        )

        self.db.add_all([
            workspace,
            other_workspace,
            empty_workspace,
        ])

        self.db.flush()

        self.workspace_id = workspace.id
        self.other_workspace_id = other_workspace.id
        self.empty_workspace_id = empty_workspace.id

        policy = ensure_default_policy(
            self.db,
            self.workspace_id,
        )

        other_policy = ensure_default_policy(
            self.db,
            self.other_workspace_id,
        )

        self.policy_id = policy.id
        self.other_policy_id = other_policy.id

        self.db.commit()

    def tearDown(self):

        self.db.close()
        self.engine.dispose()

    def update(self, **changes):

        return update_scoring_policy(
            self.db,
            self.workspace_id,
            expected_policy_id=self.policy_id,
            **changes,
        )

    def count_policies(self):

        return self.db.scalar(
            select(func.count())
            .select_from(ScoringPolicy)
            .where(
                ScoringPolicy.workspace_id
                == self.workspace_id
            )
        )

    def test_create_new_version(self):

        policy = self.update(
            minimum_overall_score=85
        )

        self.assertEqual(policy.version, 2)
        self.assertNotEqual(policy.id, self.policy_id)
        self.assertTrue(policy.is_active)

    def test_previous_policy_deactivated(self):

        self.update(
            minimum_overall_score=85
        )

        previous = get_policy(
            self.db,
            self.workspace_id,
            self.policy_id,
        )

        self.assertFalse(previous.is_active)

    def test_historical_configuration_preserved(self):

        previous = get_active_policy(
            self.db,
            self.workspace_id,
        )

        snapshot = get_policy_snapshot(previous)

        self.update(
            minimum_overall_score=90,
            minimum_confidence=85,
        )

        self.assertEqual(
            get_policy_snapshot(previous),
            snapshot,
        )

    def test_partial_update_preserves_other_fields(self):

        policy = self.update(
            minimum_overall_score=88
        )

        self.assertEqual(
            policy.minimum_overall_score,
            88,
        )

        self.assertEqual(
            policy.minimum_confidence,
            70,
        )

        self.assertEqual(
            policy.weights["engagement"],
            20,
        )

    def test_custom_weights(self):

        current = get_active_policy(
            self.db,
            self.workspace_id,
        )

        weights = dict(current.weights)

        weights["engagement"] = 25
        weights["virality"] = 15

        policy = self.update(weights=weights)

        self.assertEqual(
            policy.weights["engagement"],
            25,
        )

        self.assertEqual(
            policy.weights["virality"],
            15,
        )

    def test_custom_thresholds(self):

        current = get_active_policy(
            self.db,
            self.workspace_id,
        )

        thresholds = dict(current.thresholds)

        thresholds["hook"] = 90

        policy = self.update(
            thresholds=thresholds
        )

        self.assertEqual(
            policy.thresholds["hook"],
            90,
        )

    def test_invalid_weights_rejected(self):

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.update(
                weights={"engagement": 100}
            )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_invalid_threshold_rejected(self):

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.update(
                minimum_overall_score=101
            )

    def test_invalid_confidence_rejected(self):

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.update(
                minimum_confidence=-1
            )

    def test_explicit_null_rejected(self):

        with self.assertRaises(
            ScoringConfigurationError
        ):

            self.update(
                minimum_overall_score=None
            )

    def test_no_change_does_not_create_version(self):

        policy = self.update(
            minimum_overall_score=80
        )

        self.assertEqual(
            policy.id,
            self.policy_id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_empty_update_does_not_create_version(self):

        policy = self.update()

        self.assertEqual(
            policy.id,
            self.policy_id,
        )

    def test_policy_name_update(self):

        policy = self.update(
            name="  High performance policy  "
        )

        self.assertEqual(
            policy.name,
            "High performance policy",
        )

        self.assertEqual(policy.version, 2)

    def test_invalid_policy_names(self):

        for name in [
            "",
            "   ",
            None,
            123,
            "x" * 201,
        ]:

            with self.subTest(name=name):

                with self.assertRaises(
                    ScoringPolicyError
                ):

                    self.update(name=name)

    def test_stale_policy_update_rejected(self):

        self.update(
            minimum_overall_score=85
        )

        with self.assertRaises(
            ScoringPolicyConflictError
        ):

            self.update(
                minimum_overall_score=90
            )

        self.assertEqual(
            self.count_policies(),
            2,
        )

    def test_cross_workspace_policy_rejected(self):

        with self.assertRaises(
            ScoringPolicyConflictError
        ):

            update_scoring_policy(
                self.db,
                self.workspace_id,
                expected_policy_id=self.other_policy_id,
                minimum_overall_score=90,
            )

    def test_workspace_isolation(self):

        self.update(
            minimum_overall_score=90
        )

        other = get_active_policy(
            self.db,
            self.other_workspace_id,
        )

        self.assertEqual(
            other.id,
            self.other_policy_id,
        )

        self.assertEqual(
            other.minimum_overall_score,
            80,
        )

    def test_missing_workspace(self):

        with self.assertRaises(
            ScoringWorkspaceNotFoundError
        ):

            update_scoring_policy(
                self.db,
                str(uuid4()),
                expected_policy_id=self.policy_id,
                minimum_overall_score=90,
            )

    def test_missing_active_policy(self):

        with self.assertRaises(
            ScoringPolicyNotFoundError
        ):

            update_scoring_policy(
                self.db,
                self.empty_workspace_id,
                expected_policy_id=self.policy_id,
                minimum_overall_score=90,
            )

    def test_sequential_versions(self):

        second = self.update(
            minimum_overall_score=85
        )

        third = update_scoring_policy(
            self.db,
            self.workspace_id,
            expected_policy_id=second.id,
            minimum_overall_score=90,
        )

        self.assertEqual(third.version, 3)

        history = list_policies(
            self.db,
            self.workspace_id,
        )

        self.assertEqual(
            [policy.version for policy in history],
            [3, 2, 1],
        )

    def test_only_one_active_policy(self):

        self.update(
            minimum_overall_score=85
        )

        count = self.db.scalar(
            select(func.count())
            .select_from(ScoringPolicy)
            .where(
                ScoringPolicy.workspace_id
                == self.workspace_id,
                ScoringPolicy.is_active.is_(True),
            )
        )

        self.assertEqual(count, 1)

    def test_outer_transaction_rollback(self):

        self.update(
            minimum_overall_score=85
        )

        self.db.rollback()

        active = get_active_policy(
            self.db,
            self.workspace_id,
        )

        self.assertEqual(
            active.id,
            self.policy_id,
        )

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_failed_insert_restores_previous_policy(self):

        original_add = self.db.add

        def fail_new_policy(instance, *args, **kwargs):

            if (
                isinstance(instance, ScoringPolicy)
                and instance.version == 2
            ):

                raise IntegrityError(
                    "simulated policy insertion",
                    {},
                    Exception("Simulated failure"),
                )

            return original_add(
                instance,
                *args,
                **kwargs,
            )

        with patch.object(
            self.db,
            "add",
            side_effect=fail_new_policy,
        ):

            with self.assertRaises(
                ScoringPolicyConflictError
            ):

                self.update(
                    minimum_overall_score=85
                )

        active = get_active_policy(
            self.db,
            self.workspace_id,
        )

        self.assertEqual(
            active.id,
            self.policy_id,
        )

        self.assertTrue(active.is_active)

        self.assertEqual(
            self.count_policies(),
            1,
        )

    def test_new_version_persists_after_commit(self):

        policy = self.update(
            minimum_overall_score=85
        )

        policy_id = policy.id

        self.db.commit()
        self.db.close()

        with Session(self.engine) as new_db:

            restored = get_active_policy(
                new_db,
                self.workspace_id,
            )

            self.assertEqual(
                restored.id,
                policy_id,
            )

            self.assertEqual(
                restored.version,
                2,
            )

    def test_default_initialization_preserves_new_version(self):

        updated = self.update(
            minimum_overall_score=90
        )

        restored = ensure_default_policy(
            self.db,
            self.workspace_id,
        )

        self.assertEqual(
            restored.id,
            updated.id,
        )

        self.assertEqual(
            self.count_policies(),
            2,
        )


if __name__ == "__main__":

    unittest.main()
