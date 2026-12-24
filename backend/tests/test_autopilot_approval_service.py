import unittest
from datetime import timezone
from app.models import ContentRightsEvidenceRecord
from app.services.clip_library_service import clip_query

from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

import test_autopilot_hold_service as fixtures

from app.models import (
    ClipAutopilot,
    AutopilotEvent,
    AutopilotPolicy,
    ReviewDecision,
)

from app.services.autopilot_approval_service import (
    AutopilotApprovalError,
    automatically_approve_clip,
)


class TestAutopilotApprovalService(unittest.TestCase):

    base = fixtures.TestAutopilotHoldService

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

    def prepare_deadline(self, *, with_rights=True):

        result = self.prepare()

        if with_rights:
            from app.models import ClipAsset
            video = self.db.execute(clip_query().where(ClipAsset.id == self.clip.id)).one()[3]
            self.db.add(ContentRightsEvidenceRecord(
                workspace_id=self.workspace.id, video_id=video.id, basis="owned",
                evidence_reference="synthetic-approval-only", verified_by="test",
                verified_at=datetime.now(timezone.utc), editing_allowed=True,
                redistribution_allowed=True, commercial_use_allowed=True,
            ))
            self.db.commit()

        return datetime.fromisoformat(
            result["review_deadline_at"]
        )

    def automatic_approval(self, now):

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            with patch(
                "app.services.autopilot_approval_service.utc_now",
                return_value=now,
            ):

                return automatically_approve_clip(
                    session,
                    workspace_id=workspace_id,
                    clip_asset_id=clip_id,
                )

    def test_missing_rights_prevents_automatic_approval(self):
        deadline = self.prepare_deadline(with_rights=False)
        with self.assertRaisesRegex(AutopilotApprovalError, "rights"):
            self.automatic_approval(deadline)
        self.assert_review_status("pending_review")

    def test_01_approve_at_deadline(self):

        deadline = self.prepare_deadline()

        result = self.automatic_approval(deadline)

        self.assertTrue(result["changed"])

        self.assertEqual(
            result["state"], "approved"
        )

        self.assertEqual(
            result["approval_origin"],
            "automation",
        )

        self.assert_review_status("approved")

    def test_02_approve_after_deadline(self):

        deadline = self.prepare_deadline()

        result = self.automatic_approval(
            deadline + timedelta(hours=2)
        )

        self.assertTrue(result["changed"])

    def test_03_early_approval_rejected(self):

        deadline = self.prepare_deadline()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                deadline - timedelta(microseconds=1)
            )

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

    def test_04_automation_review_record(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        self.automatic_approval(deadline)

        self.assertEqual(
            self.count(ReviewDecision),
            before + 1,
        )

        review = self.db.scalars(
            select(ReviewDecision)
            .where(
                ReviewDecision.clip_asset_id
                == self.clip.id,
                ReviewDecision.reviewer_type
                == "automation",
            )
            .order_by(
                ReviewDecision.created_at.desc()
            )
        ).first()

        self.assertEqual(
            review.decision, "approved"
        )

        self.assertEqual(
            review.previous_status,
            "pending_review",
        )

        self.assertEqual(
            review.reviewer_identifier,
            "clipflow-autopilot",
        )

    def test_05_automation_audit_event(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        event = self.latest_event()

        self.assertEqual(
            event.event, "automatic_approve"
        )

        self.assertEqual(
            event.actor, "automation"
        )

        self.assertEqual(
            event.previous_state,
            "pending_review",
        )

        self.assertEqual(
            event.new_state, "approved"
        )

        self.assertEqual(
            event.state_version, 3
        )

        self.assertTrue(
            event.event_metadata[
                "score_validation_passed"
            ]
        )

        self.assertTrue(
            event.event_metadata[
                "media_validation_passed"
            ]
        )

    def test_06_duplicate_approval_is_idempotent(self):

        deadline = self.prepare_deadline()

        first = self.automatic_approval(deadline)

        reviews = self.count(ReviewDecision)

        events = self.count(AutopilotEvent)

        second = self.automatic_approval(
            deadline + timedelta(minutes=5)
        )

        self.assertFalse(second["changed"])

        self.assertEqual(
            first["approved_at"],
            second["approved_at"],
        )

        self.assertEqual(
            self.count(ReviewDecision), reviews
        )

        self.assertEqual(
            self.count(AutopilotEvent), events
        )

    def test_07_human_hold_prevents_approval(self):

        deadline = self.prepare_deadline()

        self.hold_operation()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assertEqual(
            self.lifecycle().state, "held"
        )

        self.assert_review_status(
            "pending_review"
        )

    def test_08_human_rejection_prevents_approval(self):

        deadline = self.prepare_deadline()

        self.review("reject")

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status("rejected")

        self.assertEqual(
            self.lifecycle().state, "rejected"
        )

    def test_09_human_approval_is_not_overwritten(self):

        deadline = self.prepare_deadline()

        self.review("approve")

        before = self.count(ReviewDecision)

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assertEqual(
            self.lifecycle().approval_origin,
            "human",
        )

        self.assertEqual(
            self.count(ReviewDecision), before
        )

    def test_10_inconsistent_score_prevents_approval(self):

        deadline = self.prepare_deadline()

        self.score.overall_score = 99

        self.db.commit()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_11_disabled_policy_prevents_approval(self):

        deadline = self.prepare_deadline()

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        configuration = dict(
            policy.configuration
        )

        configuration["enabled"] = False

        policy.configuration = configuration

        self.db.commit()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_12_missing_media_prevents_approval(self):

        deadline = self.prepare_deadline()

        self.clip.clip_path = (
            self.clip.clip_path + ".missing"
        )

        self.db.commit()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

    def test_13_audit_failure_rolls_back(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_approval_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected audit failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected audit failure",
            ):

                self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(ReviewDecision), before
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_14_review_failure_rolls_back(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_approval_service.ReviewDecision",
            side_effect=RuntimeError(
                "Injected review failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected review failure",
            ):

                self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(ReviewDecision), before
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

    def test_15_serialization_failure_rolls_back(self):

        deadline = self.prepare_deadline()

        before = self.count(ReviewDecision)

        with patch(
            "app.services.autopilot_approval_service.serialize_approval",
            side_effect=RuntimeError(
                "Injected response failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected response failure",
            ):

                self.automatic_approval(deadline)

        self.assert_review_status(
            "pending_review"
        )

        self.assertEqual(
            self.count(ReviewDecision), before
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_16_no_publishing_authorization(self):

        deadline = self.prepare_deadline()

        result = self.automatic_approval(deadline)

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_17_release_requires_fresh_deadline(self):

        original = self.prepare_deadline()

        self.hold_operation()

        self.hold_operation("release")

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                original + timedelta(hours=1)
            )

        self.assertEqual(
            self.lifecycle().state,
            "awaiting_eligibility",
        )

        self.assert_review_status(
            "pending_review"
        )

    def test_18_approval_requires_enrollment(self):

        self.prepare_eligible_score()

        with self.assertRaises(
            AutopilotApprovalError
        ):

            self.automatic_approval(
                datetime.now().astimezone()
            )

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )


if __name__ == "__main__":
    unittest.main()
