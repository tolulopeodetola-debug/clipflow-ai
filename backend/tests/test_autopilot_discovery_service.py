import unittest

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import select

import test_autopilot_approval_service as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    AutopilotPolicy,
    ReviewDecision,
)

from app.services.autopilot_discovery_service import (
    AutopilotDiscoveryError,
    discover_autopilot_work,
)


class TestAutopilotDiscoveryService(unittest.TestCase):

    base = fixtures.TestAutopilotApprovalService

    setUp = base.setUp
    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    enroll = base.enroll
    count = base.count
    lifecycle = base.lifecycle
    latest_event = base.latest_event
    prepare = base.prepare
    review = base.review
    assert_review_status = base.assert_review_status
    hold_operation = base.hold_operation
    prepare_deadline = base.prepare_deadline
    automatic_approval = base.automatic_approval

    def discover(self, now=None, limit=50):

        self.db.expire_all()

        with patch(
            "app.services.autopilot_discovery_service.utc_now",
            return_value=(
                now or datetime.now(timezone.utc)
            ),
        ):

            return discover_autopilot_work(
                self.db,
                limit=limit,
            )

    def selected_clip(self, items):

        return [
            item
            for item in items
            if item.clip_asset_id == self.clip.id
        ]

    def update_configuration(self, **overrides):

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        configuration = dict(
            policy.configuration
        )

        configuration.update(overrides)

        policy.configuration = configuration

        self.db.commit()

    def test_01_no_policy_no_work(self):

        self.assertEqual(
            self.discover(),
            [],
        )

    def test_02_unenrolled_clip_discovered(self):

        self.prepare_eligible_score()

        items = self.selected_clip(
            self.discover()
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "enroll",
        )

        self.assertIsNone(
            items[0].lifecycle_id
        )

    def test_only_active_requested_brand_is_discovered(self):
        from app.models import ContentProfile
        self.prepare_eligible_score()
        self.assertTrue(discover_autopilot_work(self.db, workspace_id=self.workspace.id))
        self.assertEqual(discover_autopilot_work(self.db, workspace_id="other"), [])
        self.db.add(ContentProfile(workspace_id=self.workspace.id, status="paused"))
        self.db.flush()
        self.assertEqual(self.discover(), [])

    def test_03_pending_deadline_not_due(self):

        deadline = self.prepare_deadline()

        items = self.selected_clip(
            self.discover(
                deadline - timedelta(seconds=1)
            )
        )

        self.assertEqual(items, [])

    def test_04_due_deadline_discovered(self):

        deadline = self.prepare_deadline()

        items = self.selected_clip(
            self.discover(deadline)
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "automatic_approve",
        )

        self.assertEqual(
            items[0].lifecycle_id,
            self.lifecycle().id,
        )

    def test_05_overdue_deadline_discovered(self):

        deadline = self.prepare_deadline()

        items = self.selected_clip(
            self.discover(
                deadline + timedelta(hours=1)
            )
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "automatic_approve",
        )

    def test_06_held_clip_excluded(self):

        deadline = self.prepare_deadline()

        self.hold_operation()

        self.assertEqual(
            self.selected_clip(
                self.discover(deadline)
            ),
            [],
        )

    def test_07_rejected_clip_excluded(self):

        deadline = self.prepare_deadline()

        self.review("reject")

        self.assertEqual(
            self.selected_clip(
                self.discover(deadline)
            ),
            [],
        )

    def test_08_human_approved_clip_excluded(self):

        deadline = self.prepare_deadline()

        self.review("approve")

        self.assertEqual(
            self.selected_clip(
                self.discover(deadline)
            ),
            [],
        )

    def test_09_automatically_approved_clip_excluded(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        self.assertEqual(
            self.selected_clip(
                self.discover(deadline)
            ),
            [],
        )

    def test_10_released_clip_discovered_for_enrollment(self):

        self.prepare()

        self.hold_operation()

        self.hold_operation("release")

        items = self.selected_clip(
            self.discover()
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "enroll",
        )

    def test_11_reopened_clip_discovered_for_enrollment(self):

        self.prepare()

        self.review("reject")

        self.review("reopen")

        items = self.selected_clip(
            self.discover()
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].action,
            "enroll",
        )

    def test_12_disabled_policy_excluded(self):

        self.prepare_eligible_score()

        self.update_configuration(
            enabled=False
        )

        self.assertEqual(
            self.discover(),
            [],
        )

    def test_13_disabled_automatic_approval_excluded(self):

        self.prepare_eligible_score()

        self.update_configuration(
            automatic_approval_enabled=False
        )

        self.assertEqual(
            self.discover(),
            [],
        )

    def test_14_mandatory_human_review_excluded(self):

        self.prepare_eligible_score()

        self.update_configuration(
            human_review_required=True,
            automatic_approval_enabled=False,
        )

        self.assertEqual(
            self.discover(),
            [],
        )

    def test_legacy_profile_human_review_overrides_enabled_automation(self):
        from app.models import Workspace
        from app.services.profiles_service import ensure_profile

        self.prepare_eligible_score()
        self.assertTrue(self.discover())
        policy = self.db.scalars(select(AutopilotPolicy)).one()
        profile = ensure_profile(self.db, self.db.get(Workspace, policy.workspace_id))
        profile.review_mode = "human_review"
        self.db.commit()
        self.assertEqual(self.discover(), [])

    def test_15_invalid_configuration_excluded(self):

        self.prepare_eligible_score()

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        policy.configuration = {
            "invalid": True
        }

        self.db.commit()

        self.assertEqual(
            self.discover(),
            [],
        )

    def test_16_failed_quality_excluded(self):

        self.prepare_eligible_score()

        self.clip.quality_status = "failed"

        self.db.commit()

        self.assertEqual(
            self.selected_clip(
                self.discover()
            ),
            [],
        )

    def test_17_due_approval_prioritized(self):

        deadline = self.prepare_deadline()

        items = self.discover(
            deadline,
            limit=1,
        )

        self.assertEqual(len(items), 1)

        self.assertEqual(
            items[0].clip_asset_id,
            self.clip.id,
        )

        self.assertEqual(
            items[0].action,
            "automatic_approve",
        )

    def test_18_limit_enforced(self):

        self.prepare_eligible_score()

        items = self.discover(limit=1)

        self.assertLessEqual(
            len(items),
            1,
        )

    def test_19_invalid_limits_rejected(self):

        for limit in (
            0,
            -1,
            1001,
            True,
            1.5,
            "50",
        ):

            with self.subTest(limit=limit):

                with self.assertRaises(
                    AutopilotDiscoveryError
                ):

                    self.discover(limit=limit)

    def test_20_discovery_does_not_write(self):

        self.prepare_eligible_score()

        before = {
            model: self.count(model)
            for model in (
                ClipAutopilot,
                AutopilotEvent,
                ReviewDecision,
            )
        }

        self.discover()

        self.assertFalse(self.db.new)

        self.assertFalse(self.db.dirty)

        self.assertFalse(self.db.deleted)

        for model, count in before.items():

            self.assertEqual(
                self.count(model),
                count,
            )

    def test_21_repeated_discovery_preserves_deadline(self):

        deadline = self.prepare_deadline()

        original = self.lifecycle().review_deadline_at

        for _ in range(3):

            self.discover(deadline)

        self.assertEqual(
            self.lifecycle().review_deadline_at,
            original,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_22_work_item_serialization(self):

        self.prepare_eligible_score()

        item = self.selected_clip(
            self.discover()
        )[0]

        payload = item.to_dict()

        self.assertEqual(
            payload["workspace_id"],
            self.workspace.id,
        )

        self.assertEqual(
            payload["clip_asset_id"],
            self.clip.id,
        )

        self.assertEqual(
            payload["action"],
            "enroll",
        )

        self.assertNotIn(
            "publishing_authorized",
            payload,
        )

    def test_23_outdated_policy_excluded(self):

        deadline = self.prepare_deadline()

        original = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        original.is_active = False

        self.db.flush()

        replacement = AutopilotPolicy(
            workspace_id=self.workspace.id,
            name="Replacement policy",
            version=original.version + 1,
            configuration=dict(
                original.configuration
            ),
            is_active=True,
        )

        self.db.add(replacement)

        self.db.commit()

        self.assertEqual(
            self.selected_clip(
                self.discover(deadline)
            ),
            [],
        )

    def test_24_approved_release_excluded(self):

        self.prepare()

        self.review("approve")

        self.hold_operation()

        self.hold_operation("release")

        self.assertEqual(
            self.selected_clip(
                self.discover()
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
