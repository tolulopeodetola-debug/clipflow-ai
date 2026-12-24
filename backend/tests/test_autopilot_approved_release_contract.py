import unittest

from app.services.autopilot_contracts import (
    AutopilotContractError,
    AutopilotState,
    TransitionContext,
    TransitionEvent,
    validate_transition,
)


class TestApprovedReleaseContract(unittest.TestCase):

    def restore(
        self,
        *,
        state="held",
        actor="human",
        **overrides,
    ):

        values = {
            "human_hold_active": True,
            "review_status": "approved",
            "existing_approval_confirmed": True,
            "handoff_recorded": False,
        }

        values.update(overrides)

        return validate_transition(
            current_state=state,
            event="human_release_approved",
            actor=actor,
            context=TransitionContext(**values),
        )

    def test_01_restore_approved(self):

        result = self.restore()

        self.assertEqual(
            result.new_state,
            AutopilotState.APPROVED,
        )

        self.assertTrue(result.changed)

    def test_02_correct_audit_event(self):

        result = self.restore()

        self.assertEqual(
            result.event,
            TransitionEvent.HUMAN_RELEASE_APPROVED,
        )

    def test_03_no_new_approval_origin(self):

        result = self.restore()

        self.assertIsNone(
            result.approval_origin
        )

    def test_04_requires_active_hold(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                human_hold_active=False
            )

    def test_05_requires_approved_review(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                review_status="pending_review"
            )

    def test_06_rejected_clip_cannot_restore(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                review_status="rejected"
            )

    def test_07_requires_approval_evidence(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                existing_approval_confirmed=False
            )

    def test_08_recorded_handoff_blocks_restore(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                handoff_recorded=True
            )

    def test_09_automation_cannot_release(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                actor="automation"
            )

    def test_10_system_cannot_release(self):

        with self.assertRaises(
            AutopilotContractError
        ):

            self.restore(
                actor="system"
            )

    def test_11_only_held_state_allowed(self):

        for state in AutopilotState:

            if state == AutopilotState.HELD:
                continue

            with self.subTest(state=state):

                with self.assertRaises(
                    AutopilotContractError
                ):

                    self.restore(
                        state=state
                    )

    def test_12_strict_approval_boolean(self):

        for value in (1, 0, None, "true", []):

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotContractError
                ):

                    TransitionContext(
                        existing_approval_confirmed=value
                    )

    def test_13_pending_release_unchanged(self):

        result = validate_transition(
            current_state="held",
            event="human_release",
            actor="human",
            context=TransitionContext(
                human_hold_active=True,
                review_status="pending_review",
            ),
        )

        self.assertEqual(
            result.new_state,
            AutopilotState.AWAITING_ELIGIBILITY,
        )

    def test_14_no_publishing_authorization(self):

        result = self.restore().to_dict()

        self.assertNotIn(
            "publishing_authorized",
            result,
        )

        self.assertIsNone(
            result["approval_origin"]
        )


if __name__ == "__main__":

    unittest.main()
