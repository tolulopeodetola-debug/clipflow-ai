import unittest

from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.orm import Session

import test_autopilot_eligibility_final as fixtures

from app.models import (
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
)

from app.services.autopilot_deadline_service import (
    AutopilotDeadlineError,
    enroll_clip_for_review,
)

from app.services.autopilot_config import (
    get_default_autopilot_configuration,
)


class TestAutopilotDeadlineService(unittest.TestCase):

    setUp = fixtures.TestFinalAutopilotEligibility.setUp

    evaluate = fixtures.TestFinalAutopilotEligibility.evaluate

    make_policy = fixtures.TestFinalAutopilotEligibility.make_policy

    prepare_eligible_score = (
        fixtures.TestFinalAutopilotEligibility
        .prepare_eligible_score
    )

    def enroll(self):

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            return enroll_clip_for_review(
                session,
                workspace_id=workspace_id,
                clip_asset_id=clip_id,
            )

    def count(self, model):

        self.db.expire_all()

        return self.db.scalar(
            select(func.count()).select_from(model)
        )

    def assert_no_enrollment(self):

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            0,
        )

    def update_configuration(self, **overrides):

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        configuration = (
            get_default_autopilot_configuration()
            .to_dict()
        )

        configuration.update(overrides)

        policy.configuration = configuration

        self.db.commit()

    def test_01_exceptional_review_window(self):

        self.prepare_eligible_score(value=95)

        result = self.enroll()

        self.assertTrue(result["created"])

        self.assertEqual(
            result["review_duration_minutes"],
            30,
        )

        self.assertEqual(
            result["state"],
            "pending_review",
        )

    def test_02_high_review_window(self):

        self.prepare_eligible_score(value=87)

        result = self.enroll()

        self.assertEqual(
            result["review_duration_minutes"],
            60,
        )

    def test_03_standard_review_window(self):

        self.prepare_eligible_score(value=82)

        result = self.enroll()

        self.assertEqual(
            result["review_duration_minutes"],
            180,
        )

    def test_04_exact_deadline_duration(self):

        self.prepare_eligible_score()

        result = self.enroll()

        started = datetime.fromisoformat(
            result["review_started_at"]
        )

        deadline = datetime.fromisoformat(
            result["review_deadline_at"]
        )

        self.assertEqual(
            deadline - started,
            timedelta(minutes=30),
        )

        self.assertEqual(
            started.utcoffset(),
            timedelta(0),
        )

    def test_05_lifecycle_persisted(self):

        self.prepare_eligible_score()

        result = self.enroll()

        self.assertEqual(
            self.count(ClipAutopilot),
            1,
        )

        lifecycle = self.db.get(
            ClipAutopilot,
            result["lifecycle_id"],
        )

        self.assertEqual(
            lifecycle.state,
            "pending_review",
        )

        self.assertEqual(
            lifecycle.state_version,
            2,
        )

        self.assertIsNone(
            lifecycle.approved_at
        )

    def test_06_audit_event_persisted(self):

        self.prepare_eligible_score()

        result = self.enroll()

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

        event = self.db.scalars(
            select(AutopilotEvent)
        ).one()

        self.assertEqual(
            event.clip_autopilot_id,
            result["lifecycle_id"],
        )

        self.assertEqual(
            event.event,
            "eligibility_passed",
        )

        self.assertEqual(
            event.actor,
            "system",
        )

        self.assertEqual(
            event.state_version,
            2,
        )

    def test_07_duplicate_enrollment(self):

        self.prepare_eligible_score()

        first = self.enroll()

        second = self.enroll()

        self.assertTrue(first["created"])

        self.assertFalse(second["created"])

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            self.count(ClipAutopilot),
            1,
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_08_deadline_not_reset(self):

        self.prepare_eligible_score()

        first = self.enroll()

        second = self.enroll()

        self.assertEqual(
            first["review_started_at"],
            second["review_started_at"],
        )

        self.assertEqual(
            first["review_deadline_at"],
            second["review_deadline_at"],
        )

    def test_09_missing_policy_rejected(self):

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_10_low_score_rejected(self):

        self.prepare_eligible_score(value=50)

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_11_human_rejection_protected(self):

        self.prepare_eligible_score()

        self.clip.review_status = "rejected"

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_12_already_approved_clip_not_enrolled(self):

        self.prepare_eligible_score()

        self.clip.review_status = "approved"

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_13_mandatory_human_review(self):

        self.prepare_eligible_score()

        self.update_configuration(
            human_review_required=True,
            automatic_approval_enabled=False,
        )

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_14_automatic_approval_disabled(self):

        self.prepare_eligible_score()

        self.update_configuration(
            automatic_approval_enabled=False,
        )

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assert_no_enrollment()

    def test_15_adaptive_review_disabled(self):

        self.prepare_eligible_score()

        self.update_configuration(
            adaptive_review_enabled=False,
        )

        result = self.enroll()

        self.assertEqual(
            result["review_duration_minutes"],
            180,
        )

    def test_16_no_automatic_authorization(self):

        self.prepare_eligible_score()

        result = self.enroll()

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_17_review_status_preserved(self):

        self.prepare_eligible_score()

        self.enroll()

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            "pending_review",
        )

    def test_18_existing_transaction_rejected(self):

        self.prepare_eligible_score()

        workspace_id = self.workspace.id

        clip_id = self.clip.id

        self.db.commit()

        self.db.execute(
            select(AutopilotPolicy)
        )

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            enroll_clip_for_review(
                self.db,
                workspace_id=workspace_id,
                clip_asset_id=clip_id,
            )

        self.db.rollback()

        self.assert_no_enrollment()


if __name__ == "__main__":
    unittest.main()
