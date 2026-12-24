import unittest

from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import select

from app.models import (
    AutopilotEvent,
    ReviewDecision,
    PublishingHandoff,
)

from app.services.autopilot_approval_provenance import (
    ApprovalProvenanceError,
    verify_approval_provenance,
)

import test_autopilot_approval_service as fixtures


class TestAutopilotStrictRestoration(unittest.TestCase):

    base = fixtures.TestAutopilotApprovalService

    def setUp(self):

        self.base.setUp(self)

        bind = self.db.get_bind()

        from sqlalchemy import inspect

        inspector = inspect(bind)

        required_tables = {
            "workspaces",
            "clip_assets",
            "clip_autopilots",
            "autopilot_policies",
            "clip_scores",
            "review_decisions",
            "autopilot_events",
        }

        existing_tables = set(
            inspector.get_table_names()
        )

        self.assertTrue(
            required_tables.issubset(existing_tables),
            "Test fixture is missing required parent tables.",
        )

        from app.db.session import engine as live_engine

        self.assertNotEqual(
            bind.url,
            live_engine.url,
            "Refusing to modify the live database.",
        )

        PublishingHandoff.__table__.create(
            bind=bind,
            checkfirst=True,
        )

        self.assertTrue(
            inspect(bind).has_table(
                "publishing_handoffs"
            )
        )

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

    def prepare_held(self):

        self.prepare()
        self.review("approve")
        self.hold_operation()

        self.db.expire_all()

        return self.approval_event()

    def approval_event(self):

        return self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id
                == self.lifecycle().id,
                AutopilotEvent.event == "human_approve",
            )
            .order_by(
                AutopilotEvent.state_version.desc()
            )
        ).first()

    def verify(self, allow_held=False):

        self.db.expire_all()

        return verify_approval_provenance(
            self.db,
            workspace_id=self.workspace.id,
            clip_asset_id=self.clip.id,
            allow_held=allow_held,
        )

    def change_metadata(self, **changes):

        event = self.approval_event()

        metadata = dict(event.event_metadata)
        metadata.update(changes)

        event.event_metadata = metadata

        self.db.commit()

    def assert_release_blocked(self):

        self.db.expire_all()

        version = self.lifecycle().state_version
        approved_at = self.lifecycle().approved_at

        reviews = self.count(ReviewDecision)
        events = self.count(AutopilotEvent)
        handoffs = self.count(PublishingHandoff)

        with self.assertRaisesRegex(
            Exception,
            "Persisted approval evidence is missing "
            "or inconsistent",
        ):
            self.hold_operation("release")

        self.db.expire_all()

        lifecycle = self.lifecycle()

        self.assertEqual(lifecycle.state, "held")

        self.assertTrue(
            lifecycle.human_hold_active
        )

        self.assertEqual(
            lifecycle.state_version,
            version,
        )

        self.assertEqual(
            lifecycle.approved_at,
            approved_at,
        )

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events,
        )

        self.assertEqual(
            self.count(PublishingHandoff),
            handoffs,
        )

        self.assert_review_status("approved")

    def test_01_valid_human_restoration(self):

        self.prepare_held()

        before = self.verify(allow_held=True)

        self.hold_operation("release")

        after = self.verify()

        self.assertEqual(
            before.review_decision_id,
            after.review_decision_id,
        )

        self.assertEqual(
            before.approval_event_id,
            after.approval_event_id,
        )

        self.assertEqual(
            before.approved_at,
            after.approved_at,
        )

        self.assertEqual(
            after.lifecycle_version,
            before.lifecycle_version + 1,
        )

    def test_02_valid_automatic_restoration(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        before = self.verify()

        self.hold_operation()
        self.hold_operation("release")

        after = self.verify()

        self.assertEqual(
            after.approval_origin,
            "automation",
        )

        self.assertEqual(
            before.review_decision_id,
            after.review_decision_id,
        )

        self.assertEqual(
            before.approved_at,
            after.approved_at,
        )

    def test_03_missing_review_linkage(self):

        self.prepare_held()

        self.change_metadata(
            review_decision_id=None
        )

        self.assert_release_blocked()

    def test_04_invalid_review_linkage(self):

        self.prepare_held()

        self.change_metadata(
            review_decision_id=(
                "00000000-0000-0000-0000-000000000000"
            )
        )

        self.assert_release_blocked()

    def test_05_workspace_mismatch(self):

        self.prepare_held()

        self.change_metadata(
            workspace_id="invalid-workspace"
        )

        self.assert_release_blocked()

    def test_06_policy_mismatch(self):

        self.prepare_held()

        self.change_metadata(
            policy_id="invalid-policy"
        )

        self.assert_release_blocked()

    def test_07_event_timestamp_mismatch(self):

        event = self.prepare_held()

        event.created_at += timedelta(seconds=1)

        self.db.commit()

        self.assert_release_blocked()

    def test_08_review_timestamp_mismatch(self):

        event = self.prepare_held()

        review = self.db.get(
            ReviewDecision,
            event.event_metadata["review_decision_id"],
        )

        review.created_at += timedelta(seconds=1)

        self.db.commit()

        self.assert_release_blocked()

    def test_09_missing_approval_event(self):

        event = self.prepare_held()

        self.db.delete(event)
        self.db.commit()

        self.assert_release_blocked()

    def test_10_verifier_failure_blocks_restoration(self):

        self.prepare_held()

        with patch(
            "app.services.autopilot_approval_provenance."
            "verify_approval_provenance",
            side_effect=ApprovalProvenanceError(
                "Injected verification failure."
            ),
        ) as verifier:

            self.assert_release_blocked()

            verifier.assert_called_once()

    def test_11_repeated_hold_release(self):

        self.prepare_held()

        original = self.verify(allow_held=True)

        for index in range(3):

            self.hold_operation("release")

            result = self.verify()

            self.assertEqual(
                original.review_decision_id,
                result.review_decision_id,
            )

            self.assertEqual(
                original.approval_event_id,
                result.approval_event_id,
            )

            if index < 2:

                self.hold_operation()

    def test_12_no_handoff_created(self):

        self.prepare_held()

        before = self.count(PublishingHandoff)

        self.hold_operation("release")

        result = self.verify()

        self.assertEqual(
            self.count(PublishingHandoff),
            before,
        )

        self.assertFalse(
            result.to_dict()["publishing_authorized"]
        )

        self.assertIsNone(
            self.lifecycle().handoff_at
        )


if __name__ == "__main__":
    unittest.main()
