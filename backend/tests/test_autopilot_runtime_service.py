import unittest

from unittest.mock import patch

from app.models import AutopilotPolicy

from app.services.autopilot_runtime_service import (
    AutopilotRuntimeError,
    load_autopilot_runtime_settings,
)

import test_autopilot_eligibility_service as fixtures


class TestAutopilotRuntimeService(unittest.TestCase):

    base = fixtures.TestAutopilotEligibilityService

    setUp = base.setUp
    make_policy = base.make_policy
    count = base.count

    def settings(self, **kwargs):

        self.db.expire_all()

        return load_autopilot_runtime_settings(
            self.db,
            **kwargs,
        )

    def prepare(self, **changes):

        self.make_policy()

        policy = self.db.query(
            AutopilotPolicy
        ).one()

        configuration = dict(
            policy.configuration
        )

        configuration.update(changes)

        policy.configuration = configuration

        self.db.commit()

        return policy

    def test_01_no_active_policies(self):

        result = self.settings()

        self.assertTrue(result.idle)

        self.assertEqual(
            result.active_policy_count, 0
        )

    def test_02_default_idle_polling_interval(self):

        self.assertEqual(
            self.settings().poll_interval_seconds,
            30,
        )

    def test_03_custom_idle_polling_interval(self):

        result = self.settings(
            fallback_poll_interval=60
        )

        self.assertEqual(
            result.poll_interval_seconds, 60
        )

    def test_04_enabled_policy_detected(self):

        self.prepare()

        result = self.settings()

        self.assertFalse(result.idle)

        self.assertEqual(
            result.enabled_policy_count, 1
        )

        self.assertEqual(
            result.automatic_approval_policy_count,
            1,
        )

    def test_05_disabled_policy_excluded(self):

        self.prepare(enabled=False)

        result = self.settings()

        self.assertTrue(result.idle)

        self.assertEqual(
            result.disabled_policy_count, 1
        )

    def test_06_automatic_approval_disabled(self):

        self.prepare(
            automatic_approval_enabled=False
        )

        result = self.settings()

        self.assertTrue(result.idle)

        self.assertEqual(
            result.enabled_policy_count, 1
        )

    def test_07_mandatory_human_review(self):

        self.prepare(
            human_review_required=True,
            automatic_approval_enabled=False,
        )

        self.assertTrue(
            self.settings().idle
        )

    def test_08_inactive_policy_excluded(self):

        policy = self.prepare()

        policy.is_active = False

        self.db.commit()

        result = self.settings()

        self.assertTrue(result.idle)

        self.assertEqual(
            result.active_policy_count, 0
        )

    def test_09_policy_polling_interval_used(self):

        self.prepare(
            worker_poll_seconds=15
        )

        self.assertEqual(
            self.settings().poll_interval_seconds,
            15,
        )

    def test_10_configuration_changes_reloaded(self):

        policy = self.prepare(
            worker_poll_seconds=10
        )

        self.assertEqual(
            self.settings().poll_interval_seconds,
            10,
        )

        configuration = dict(
            policy.configuration
        )

        configuration["worker_poll_seconds"] = 45

        policy.configuration = configuration

        self.db.commit()

        self.assertEqual(
            self.settings().poll_interval_seconds,
            45,
        )

    def test_11_invalid_policy_excluded(self):

        policy = self.prepare()

        policy.configuration = {}

        self.db.commit()

        with self.assertLogs(
            "app.services.autopilot_runtime_service",
            level="WARNING",
        ):

            result = self.settings()

        self.assertTrue(result.idle)

        self.assertEqual(
            result.invalid_policy_count, 1
        )

    def test_12_invalid_fallback_interval(self):

        for value in (
            0, -1, 301, True, 1.5, "30"
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotRuntimeError
                ):

                    self.settings(
                        fallback_poll_interval=value
                    )

    def test_13_workspace_identity_preserved(self):

        policy = self.prepare()

        result = self.settings()

        self.assertEqual(
            result.eligible_workspace_ids,
            (policy.workspace_id,),
        )

    def test_14_serialization(self):

        self.prepare()

        result = self.settings().to_dict()

        self.assertEqual(
            result["schema_version"], "1.0"
        )

        self.assertIsInstance(
            result["eligible_workspace_ids"],
            list,
        )

        self.assertFalse(result["idle"])

    def test_15_no_publishing_authorization(self):

        self.prepare()

        self.assertFalse(
            self.settings()
            .to_dict()["publishing_authorized"]
        )

    def test_16_policy_count_consistency(self):

        self.prepare()

        result = self.settings()

        self.assertEqual(
            result.active_policy_count,
            result.enabled_policy_count
            + result.disabled_policy_count
            + result.invalid_policy_count,
        )

    def test_17_read_only_configuration_loading(self):

        policy = self.prepare()

        before = dict(policy.configuration)

        self.settings()

        self.settings()

        self.db.refresh(policy)

        self.assertEqual(
            policy.configuration,
            before,
        )

        self.assertEqual(
            self.count(AutopilotPolicy), 1
        )

    def test_18_database_failure_propagates(self):

        with patch.object(
            self.db,
            "scalars",
            side_effect=RuntimeError(
                "Synthetic database failure."
            ),
        ):

            with self.assertRaises(RuntimeError):

                load_autopilot_runtime_settings(
                    self.db
                )


if __name__ == "__main__":

    unittest.main()
