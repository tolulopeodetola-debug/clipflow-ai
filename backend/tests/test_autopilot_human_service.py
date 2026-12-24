import unittest

from unittest.mock import patch

from sqlalchemy import select, text
from sqlalchemy.orm import Session

import test_autopilot_deadline_service as fixtures

from app.models import (
    ClipAsset,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_human_service import (
    AutopilotHumanInterventionError,
    apply_human_lifecycle_transition,
)


class TestAutopilotHumanService(unittest.TestCase):

    setUp = fixtures.TestAutopilotDeadlineService.setUp

    make_policy = (
        fixtures.TestAutopilotDeadlineService.make_policy
    )

    prepare_eligible_score = (
        fixtures.TestAutopilotDeadlineService
        .prepare_eligible_score
    )

    enroll = (
        fixtures.TestAutopilotDeadlineService.enroll
    )

    count = (
        fixtures.TestAutopilotDeadlineService.count
    )

    def prepare(self):

        self.prepare_eligible_score()

        return self.enroll()

    def intervene(
        self,
        action,
        reason=None,
        workspace_id=None,
        commit=True,
    ):

        workspace_id = (
            workspace_id or self.workspace.id
        )

        clip_id = self.clip.id

        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            try:

                session.execute(
                    text("BEGIN IMMEDIATE")
                )

                clip = session.get(
                    ClipAsset,
                    clip_id,
                )

                result = (
                    apply_human_lifecycle_transition(
                        session,
                        workspace_id=workspace_id,
                        clip=clip,
                        action=action,
                        reason=reason,
                    )
                )

                if commit:

                    session.commit()

                else:

                    session.rollback()

                return result

            except Exception:

                session.rollback()

                raise

    def lifecycle(self):

        self.db.expire_all()

        return self.db.scalars(
            select(ClipAutopilot)
        ).one()

    def latest_event(self):

        self.db.expire_all()

        return self.db.scalars(
            select(AutopilotEvent).order_by(
                AutopilotEvent.state_version.desc()
            )
        ).first()

    def test_01_manual_approval(self):

        self.prepare()

        result = self.intervene(
            "approve",
            "Approved manually",
        )

        self.assertEqual(
            result["state"],
            "approved",
        )

        self.assertEqual(
            result["approval_origin"],
            "human",
        )

        self.assertIsNotNone(
            self.lifecycle().approved_at
        )

    def test_02_manual_rejection(self):

        self.prepare()

        result = self.intervene(
            "reject",
            "Not suitable",
        )

        self.assertEqual(
            result["state"],
            "rejected",
        )

        self.assertIn(
            "human_rejected",
            self.lifecycle().blockers,
        )

    def test_03_manual_hold(self):

        self.prepare()

        result = self.intervene(
            "hold",
            "Review later",
        )

        self.assertEqual(
            result["state"],
            "held",
        )

        self.assertTrue(
            result["human_hold_active"]
        )

        self.assertEqual(
            result["hold_reason"],
            "Review later",
        )

        self.assertIsNotNone(
            self.lifecycle().held_at
        )

    def test_04_duplicate_hold_is_idempotent(self):

        self.prepare()

        first = self.intervene("hold")

        second = self.intervene("hold")

        self.assertTrue(first["changed"])

        self.assertFalse(second["changed"])

        self.assertEqual(
            first["state_version"],
            second["state_version"],
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            2,
        )

    def test_05_release_hold(self):

        self.prepare()

        self.intervene("hold")

        result = self.intervene("release")

        self.assertEqual(
            result["state"],
            "awaiting_eligibility",
        )

        self.assertFalse(
            result["human_hold_active"]
        )

        lifecycle = self.lifecycle()

        self.assertIsNone(lifecycle.held_at)

        self.assertIsNone(
            lifecycle.hold_reason
        )

        self.assertIsNone(
            lifecycle.review_deadline_at
        )

        self.assertIsNone(
            lifecycle.review_started_at
        )

        self.assertIsNone(
            lifecycle.review_duration_minutes
        )

    def test_06_held_clip_cannot_be_approved(self):

        self.prepare()

        self.intervene("hold")

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene("approve")

        self.assertEqual(
            self.lifecycle().state,
            "held",
        )

    def test_07_held_clip_can_be_rejected(self):

        self.prepare()

        self.intervene("hold")

        result = self.intervene("reject")

        self.assertEqual(
            result["state"],
            "rejected",
        )

        self.assertFalse(
            result["human_hold_active"]
        )

    def test_08_reopen_rejected_clip(self):

        self.prepare()

        self.intervene("reject")

        self.clip.review_status = "rejected"

        self.db.commit()

        result = self.intervene("reopen")

        self.assertEqual(
            result["state"],
            "awaiting_eligibility",
        )

        self.assertEqual(
            self.lifecycle().blockers,
            [],
        )

        self.assertIsNone(
            self.lifecycle().review_deadline_at
        )

    def test_09_reopen_approved_clip(self):

        self.prepare()

        self.intervene("approve")

        self.clip.review_status = "approved"

        self.db.commit()

        result = self.intervene("reopen")

        self.assertEqual(
            result["state"],
            "awaiting_eligibility",
        )

        self.assertIsNone(
            self.lifecycle().approval_origin
        )

        self.assertIsNone(
            self.lifecycle().approved_at
        )

    def test_10_release_without_hold_rejected(self):

        self.prepare()

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene("release")

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

    def test_11_invalid_action_rejected(self):

        self.prepare()

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene("publish")

    def test_12_invalid_reason_rejected(self):

        self.prepare()

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene(
                "hold",
                reason="x" * 2001,
            )

    def test_13_reason_normalized(self):

        self.prepare()

        self.intervene(
            "hold",
            reason="  Review later  ",
        )

        self.assertEqual(
            self.lifecycle().hold_reason,
            "Review later",
        )

    def test_14_event_history_persisted(self):

        self.prepare()

        self.intervene("hold")

        event = self.latest_event()

        self.assertEqual(
            event.previous_state,
            "pending_review",
        )

        self.assertEqual(
            event.new_state,
            "held",
        )

        self.assertEqual(
            event.event,
            "human_hold",
        )

        self.assertEqual(
            event.actor,
            "human",
        )

        self.assertEqual(
            event.state_version,
            3,
        )

    def test_15_caller_rollback(self):

        self.prepare()

        self.intervene(
            "hold",
            commit=False,
        )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_16_audit_failure_rolls_back(self):

        self.prepare()

        with patch(
            "app.services.autopilot_human_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected audit failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected audit failure",
            ):

                self.intervene("hold")

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

        self.assertEqual(
            self.count(AutopilotEvent),
            1,
        )

    def test_17_legacy_manual_review_compatible(self):

        result = self.intervene("approve")

        self.assertIsNone(result)

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

    def test_18_hold_without_lifecycle_rejected(self):

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene("hold")

        self.assertEqual(
            self.count(ClipAutopilot),
            0,
        )

    def test_19_workspace_mismatch_rejected(self):

        self.prepare()

        with self.assertRaises(
            AutopilotHumanInterventionError
        ):

            self.intervene(
                "hold",
                workspace_id=(
                    "00000000-0000-0000-0000-000000000000"
                ),
            )

        self.assertEqual(
            self.lifecycle().state,
            "pending_review",
        )

    def test_20_no_independent_review_mutation(self):

        self.prepare()

        before = self.count(ReviewDecision)

        self.intervene("approve")

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            "pending_review",
        )

        self.assertEqual(
            self.count(ReviewDecision),
            before,
        )

    def test_21_no_publishing_authorization(self):

        self.prepare()

        result = self.intervene("approve")

        self.assertFalse(
            result["publishing_authorized"]
        )

        self.assertFalse(
            result["automatic_approval_authorized"]
        )


if __name__ == "__main__":
    unittest.main()
