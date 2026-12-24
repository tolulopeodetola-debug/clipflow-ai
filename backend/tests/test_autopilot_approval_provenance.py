import unittest

from datetime import timedelta

from sqlalchemy import select

from app.models import (
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_approval_provenance import (
    ApprovalProvenanceError,
    verify_approval_provenance,
)

import test_autopilot_approval_service as fixtures


class TestAutopilotApprovalProvenance(unittest.TestCase):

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

    def verify(self, **kwargs):

        self.db.expire_all()

        options = {
            "workspace_id": self.workspace.id,
            "clip_asset_id": self.clip.id,
        }

        options.update(kwargs)

        return verify_approval_provenance(
            self.db,
            **options,
        )

    def approve(self):

        self.prepare()
        self.review("approve")

        return self.verify()

    def approval_event(self):

        return self.db.scalars(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.event == "human_approve"
            )
            .order_by(
                AutopilotEvent.state_version.desc()
            )
        ).first()

    def modify_metadata(self, **changes):

        event = self.approval_event()

        metadata = dict(event.event_metadata)
        metadata.update(changes)

        event.event_metadata = metadata

        self.db.commit()

    def test_01_human_approval(self):

        result = self.approve()

        self.assertEqual(
            result.approval_origin,
            "human",
        )

        self.assertEqual(
            result.clip_asset_id,
            self.clip.id,
        )

    def test_02_automatic_approval(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        result = self.verify()

        self.assertEqual(
            result.approval_origin,
            "automation",
        )

    def test_03_exact_review_id(self):

        result = self.approve()

        event = self.approval_event()

        self.assertEqual(
            result.review_decision_id,
            event.event_metadata["review_decision_id"],
        )

    def test_04_exact_event_id(self):

        result = self.approve()

        self.assertEqual(
            result.approval_event_id,
            self.approval_event().id,
        )

    def test_05_missing_linkage(self):

        self.approve()

        self.modify_metadata(
            review_decision_id=None
        )

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_06_nonexistent_review(self):

        self.approve()

        self.modify_metadata(
            review_decision_id=(
                "00000000-0000-0000-0000-000000000000"
            )
        )

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_07_workspace_mismatch(self):

        self.approve()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify(
                workspace_id="invalid-workspace"
            )

    def test_08_event_workspace_mismatch(self):

        self.approve()

        self.modify_metadata(
            workspace_id="invalid-workspace"
        )

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_09_event_policy_mismatch(self):

        self.approve()

        self.modify_metadata(
            policy_id="invalid-policy"
        )

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_10_timestamp_mismatch(self):

        self.approve()

        event = self.approval_event()

        event.created_at += timedelta(seconds=1)

        self.db.commit()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_11_review_timestamp_mismatch(self):

        result = self.approve()

        review = self.db.get(
            ReviewDecision,
            result.review_decision_id,
        )

        review.created_at += timedelta(seconds=1)

        self.db.commit()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_12_held_clip_blocked_by_default(self):

        self.approve()

        self.hold_operation()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_13_held_provenance_verification(self):

        original = self.approve()

        self.hold_operation()

        result = self.verify(
            allow_held=True
        )

        self.assertEqual(
            result.approval_event_id,
            original.approval_event_id,
        )

    def test_14_released_approval_preserved(self):

        original = self.approve()

        self.hold_operation()
        self.hold_operation("release")

        result = self.verify()

        self.assertEqual(
            result.review_decision_id,
            original.review_decision_id,
        )

        self.assertEqual(
            result.approval_event_id,
            original.approval_event_id,
        )

        self.assertEqual(
            result.approved_at,
            original.approved_at,
        )

    def test_15_reopened_approval_blocked(self):

        self.approve()

        self.review("reopen")

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_16_reapproval_has_new_provenance(self):

        original = self.approve()

        self.review("reopen")
        self.review("approve")

        result = self.verify()

        self.assertNotEqual(
            result.review_decision_id,
            original.review_decision_id,
        )

        self.assertNotEqual(
            result.approval_event_id,
            original.approval_event_id,
        )

    def test_17_pending_review_blocked(self):

        self.prepare()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify()

    def test_18_invalid_held_option(self):

        self.approve()

        with self.assertRaises(
            ApprovalProvenanceError
        ):
            self.verify(allow_held=1)

    def test_19_verification_does_not_create_records(self):

        self.approve()

        reviews = self.count(ReviewDecision)
        events = self.count(AutopilotEvent)

        self.verify()
        self.verify()

        self.assertEqual(
            self.count(ReviewDecision),
            reviews,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            events,
        )

    def test_20_no_publishing_authorization(self):

        result = self.approve()

        self.assertFalse(
            result.to_dict()["publishing_authorized"]
        )


if __name__ == "__main__":
    unittest.main()
