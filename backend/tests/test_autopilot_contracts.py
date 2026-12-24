import json
import unittest

from dataclasses import replace, FrozenInstanceError
from datetime import datetime, timedelta, timezone

from app.services.autopilot_contracts import (
    AutopilotContractError,
    AutopilotState as S,
    TransitionActor as A,
    TransitionEvent as E,
    ApprovalOrigin,
    ReviewWindow,
    TransitionContext,
    TRANSITION_RULES,
    create_review_window,
    validate_transition,
)


class ReviewWindowTests(unittest.TestCase):

    def setUp(self):
        self.start = datetime(
            2026, 12, 6, 10, 0,
            tzinfo=timezone.utc,
        )

    def window(self, minutes=30):
        return create_review_window(
            started_at=self.start,
            duration_minutes=minutes,
        )

    def test_confirmed_durations(self):
        for minutes in (30, 60, 180):
            with self.subTest(minutes=minutes):
                window = self.window(minutes)

                self.assertEqual(
                    window.deadline_at,
                    self.start + timedelta(
                        minutes=minutes
                    ),
                )

    def test_invalid_durations(self):
        for minutes in (
            0, -1, 181, True, 30.5, "30", None
        ):
            with self.subTest(minutes=minutes):
                with self.assertRaises(
                    AutopilotContractError
                ):
                    self.window(minutes)

    def test_before_deadline(self):
        window = self.window()

        self.assertFalse(
            window.is_due(
                window.deadline_at
                - timedelta(microseconds=1)
            )
        )

    def test_exact_deadline(self):
        window = self.window()

        self.assertTrue(
            window.is_due(window.deadline_at)
        )

    def test_after_deadline(self):
        window = self.window()

        self.assertTrue(
            window.is_due(
                window.deadline_at
                + timedelta(hours=1)
            )
        )

    def test_naive_start_rejected(self):
        with self.assertRaises(
            AutopilotContractError
        ):
            create_review_window(
                started_at=self.start.replace(
                    tzinfo=None
                ),
                duration_minutes=30,
            )

    def test_naive_current_time_rejected(self):
        with self.assertRaises(
            AutopilotContractError
        ):
            self.window().is_due(
                self.start.replace(tzinfo=None)
            )

    def test_timezone_normalization(self):
        local = self.start.astimezone(
            timezone(timedelta(hours=-7))
        )

        window = create_review_window(
            started_at=local,
            duration_minutes=30,
        )

        self.assertEqual(
            window.started_at,
            self.start,
        )

        self.assertEqual(
            window.started_at.tzinfo,
            timezone.utc,
        )

    def test_inconsistent_deadline_rejected(self):
        with self.assertRaises(
            AutopilotContractError
        ):
            ReviewWindow(
                started_at=self.start,
                deadline_at=self.start,
                duration_minutes=30,
            )

    def test_serialization(self):
        payload = self.window().to_dict()

        self.assertEqual(
            payload["duration_minutes"],
            30,
        )

        json.dumps(payload, allow_nan=False)

    def test_immutable_window(self):
        window = self.window()

        with self.assertRaises(FrozenInstanceError):
            window.duration_minutes = 180


class AutopilotTransitionTests(unittest.TestCase):

    def setUp(self):
        self.start = datetime(
            2026, 12, 6, 10, 0,
            tzinfo=timezone.utc,
        )

        self.window = create_review_window(
            started_at=self.start,
            duration_minutes=30,
        )

        self.context = TransitionContext(
            eligibility_confirmed=True,
            autopilot_enabled=True,
            automatic_approval_enabled=True,
            human_review_required=False,
            automatic_queue_handoff_enabled=True,
            mandatory_readiness_confirmed=True,
            review_status="pending_review",
            review_window=self.window,
            now=self.window.deadline_at,
        )

    def transition(
        self,
        state,
        event,
        actor,
        context=None,
    ):
        return validate_transition(
            current_state=state,
            event=event,
            actor=actor,
            context=(
                self.context
                if context is None
                else context
            ),
        )

    def assert_denied(
        self,
        state,
        event,
        actor,
        context=None,
    ):
        with self.assertRaises(
            AutopilotContractError
        ):
            self.transition(
                state,
                event,
                actor,
                context,
            )

    def test_state_count(self):
        self.assertEqual(len(S), 8)

    def test_every_event_has_rule(self):
        self.assertEqual(
            set(TRANSITION_RULES),
            set(E),
        )

    def test_rules_are_immutable(self):
        with self.assertRaises(TypeError):
            TRANSITION_RULES[E.HUMAN_APPROVE] = None

    def test_initial_eligibility_pass(self):
        result = self.transition(
            S.AWAITING_ELIGIBILITY,
            E.ELIGIBILITY_PASSED,
            A.SYSTEM,
        )

        self.assertEqual(
            result.new_state,
            S.PENDING_REVIEW,
        )

    def test_eligibility_failure(self):
        for state in (
            S.AWAITING_ELIGIBILITY,
            S.PENDING_REVIEW,
            S.BLOCKED,
        ):
            with self.subTest(state=state):
                result = self.transition(
                    state,
                    E.ELIGIBILITY_FAILED,
                    A.SYSTEM,
                )

                self.assertEqual(
                    result.new_state,
                    S.BLOCKED,
                )

    def test_blocked_clip_reevaluation(self):
        result = self.transition(
            S.BLOCKED,
            E.REEVALUATE,
            A.SYSTEM,
        )

        self.assertEqual(
            result.new_state,
            S.AWAITING_ELIGIBILITY,
        )

    def test_blocked_clip_can_become_eligible(self):
        result = self.transition(
            S.BLOCKED,
            E.ELIGIBILITY_PASSED,
            A.SYSTEM,
        )

        self.assertEqual(
            result.new_state,
            S.PENDING_REVIEW,
        )

    def test_eligibility_requires_confirmation(self):
        self.assert_denied(
            S.AWAITING_ELIGIBILITY,
            E.ELIGIBILITY_PASSED,
            A.SYSTEM,
            replace(
                self.context,
                eligibility_confirmed=False,
            ),
        )

    def test_eligibility_cannot_override_rejection(self):
        self.assert_denied(
            S.REJECTED,
            E.ELIGIBILITY_PASSED,
            A.SYSTEM,
        )

    def test_eligibility_cannot_override_hold(self):
        self.assert_denied(
            S.HELD,
            E.ELIGIBILITY_PASSED,
            A.SYSTEM,
        )

    def test_human_hold(self):
        result = self.transition(
            S.PENDING_REVIEW,
            E.HUMAN_HOLD,
            A.HUMAN,
        )

        self.assertEqual(
            result.new_state,
            S.HELD,
        )

    def test_automation_cannot_release_hold(self):
        self.assert_denied(
            S.HELD,
            E.HUMAN_RELEASE,
            A.AUTOMATION,
        )

    def test_human_release(self):
        result = self.transition(
            S.HELD,
            E.HUMAN_RELEASE,
            A.HUMAN,
            replace(
                self.context,
                human_hold_active=True,
            ),
        )

        self.assertEqual(
            result.new_state,
            S.AWAITING_ELIGIBILITY,
        )

    def test_release_requires_active_hold(self):
        self.assert_denied(
            S.HELD,
            E.HUMAN_RELEASE,
            A.HUMAN,
        )

    def test_human_rejection(self):
        result = self.transition(
            S.PENDING_REVIEW,
            E.HUMAN_REJECT,
            A.HUMAN,
        )

        self.assertEqual(
            result.new_state,
            S.REJECTED,
        )

    def test_human_reopen_rejected(self):
        result = self.transition(
            S.REJECTED,
            E.HUMAN_REOPEN,
            A.HUMAN,
            replace(
                self.context,
                review_status="rejected",
            ),
        )

        self.assertEqual(
            result.new_state,
            S.AWAITING_ELIGIBILITY,
        )

    def test_automation_cannot_reopen(self):
        self.assert_denied(
            S.REJECTED,
            E.HUMAN_REOPEN,
            A.AUTOMATION,
        )

    def test_human_approval_origin(self):
        result = self.transition(
            S.PENDING_REVIEW,
            E.HUMAN_APPROVE,
            A.HUMAN,
        )

        self.assertEqual(
            result.new_state,
            S.APPROVED,
        )

        self.assertEqual(
            result.approval_origin,
            ApprovalOrigin.HUMAN,
        )

    def test_human_approval_preserves_existing_behavior(self):
        result = self.transition(
            S.BLOCKED,
            E.HUMAN_APPROVE,
            A.HUMAN,
            replace(
                self.context,
                eligibility_confirmed=False,
            ),
        )

        self.assertEqual(
            result.new_state,
            S.APPROVED,
        )

    def test_human_cannot_approve_held_clip(self):
        self.assert_denied(
            S.HELD,
            E.HUMAN_APPROVE,
            A.HUMAN,
        )

    def test_human_cannot_approve_rejected_clip(self):
        self.assert_denied(
            S.REJECTED,
            E.HUMAN_APPROVE,
            A.HUMAN,
        )

    def test_automatic_approval_at_deadline(self):
        result = self.transition(
            S.PENDING_REVIEW,
            E.AUTOMATIC_APPROVE,
            A.AUTOMATION,
        )

        self.assertEqual(
            result.new_state,
            S.APPROVED,
        )

        self.assertEqual(
            result.approval_origin,
            ApprovalOrigin.AUTOMATION,
        )

    def test_automatic_approval_before_deadline(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            E.AUTOMATIC_APPROVE,
            A.AUTOMATION,
            replace(
                self.context,
                now=self.start,
            ),
        )

    def test_automatic_approval_protected_states(self):
        for state in S:
            if state == S.PENDING_REVIEW:
                continue

            with self.subTest(state=state):
                self.assert_denied(
                    state,
                    E.AUTOMATIC_APPROVE,
                    A.AUTOMATION,
                )

    def test_automatic_approval_mandatory_guards(self):
        cases = {
            "eligibility_confirmed": False,
            "autopilot_enabled": False,
            "automatic_approval_enabled": False,
            "human_review_required": True,
            "human_hold_active": True,
            "handoff_recorded": True,
            "review_status": "rejected",
            "review_window": None,
            "now": None,
        }

        for field, value in cases.items():
            with self.subTest(field=field):
                self.assert_denied(
                    S.PENDING_REVIEW,
                    E.AUTOMATIC_APPROVE,
                    A.AUTOMATION,
                    replace(
                        self.context,
                        **{field: value},
                    ),
                )

    def test_default_context_fails_closed(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            E.AUTOMATIC_APPROVE,
            A.AUTOMATION,
            TransitionContext(),
        )

    def test_human_cannot_impersonate_automation(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            E.AUTOMATIC_APPROVE,
            A.HUMAN,
        )

    def test_handoff_request(self):
        result = self.transition(
            S.APPROVED,
            E.REQUEST_HANDOFF,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
            ),
        )

        self.assertEqual(
            result.new_state,
            S.HANDOFF_PENDING,
        )

    def test_handoff_mandatory_guards(self):
        base = replace(
            self.context,
            review_status="approved",
        )

        cases = {
            "autopilot_enabled": False,
            "automatic_queue_handoff_enabled": False,
            "eligibility_confirmed": False,
            "mandatory_readiness_confirmed": False,
            "review_status": "pending_review",
            "human_hold_active": True,
            "handoff_recorded": True,
        }

        for field, value in cases.items():
            with self.subTest(field=field):
                self.assert_denied(
                    S.APPROVED,
                    E.REQUEST_HANDOFF,
                    A.SYSTEM,
                    replace(
                        base,
                        **{field: value},
                    ),
                )

    def test_handoff_completion(self):
        result = self.transition(
            S.HANDOFF_PENDING,
            E.HANDOFF_COMPLETED,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
                handoff_recorded=True,
            ),
        )

        self.assertEqual(
            result.new_state,
            S.QUEUED,
        )

    def test_handoff_requires_persistent_record(self):
        self.assert_denied(
            S.HANDOFF_PENDING,
            E.HANDOFF_COMPLETED,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
            ),
        )

    def test_handoff_completion_revalidates_guards(self):
        base = replace(
            self.context,
            review_status="approved",
            handoff_recorded=True,
        )

        for field, value in {
            "eligibility_confirmed": False,
            "mandatory_readiness_confirmed": False,
            "human_hold_active": True,
            "review_status": "rejected",
            "autopilot_enabled": False,
            "automatic_queue_handoff_enabled": False,
        }.items():
            with self.subTest(field=field):
                self.assert_denied(
                    S.HANDOFF_PENDING,
                    E.HANDOFF_COMPLETED,
                    A.SYSTEM,
                    replace(
                        base,
                        **{field: value},
                    ),
                )

    def test_duplicate_handoff_is_idempotent(self):
        result = self.transition(
            S.QUEUED,
            E.HANDOFF_COMPLETED,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
                handoff_recorded=True,
            ),
        )

        self.assertFalse(result.changed)

        self.assertEqual(
            result.new_state,
            S.QUEUED,
        )

    def test_queued_cannot_request_another_handoff(self):
        self.assert_denied(
            S.QUEUED,
            E.REQUEST_HANDOFF,
            A.SYSTEM,
        )

    def test_unrecorded_handoff_can_be_cancelled(self):
        result = self.transition(
            S.HANDOFF_PENDING,
            E.HANDOFF_CANCELLED,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
            ),
        )

        self.assertEqual(
            result.new_state,
            S.APPROVED,
        )

    def test_recorded_handoff_cannot_be_cancelled(self):
        self.assert_denied(
            S.HANDOFF_PENDING,
            E.HANDOFF_CANCELLED,
            A.SYSTEM,
            replace(
                self.context,
                review_status="approved",
                handoff_recorded=True,
            ),
        )

    def test_recorded_handoff_cannot_be_reopened(self):
        self.assert_denied(
            S.HANDOFF_PENDING,
            E.HUMAN_REOPEN,
            A.HUMAN,
            replace(
                self.context,
                review_status="approved",
                handoff_recorded=True,
            ),
        )

    def test_invalid_state(self):
        self.assert_denied(
            "unknown",
            E.HUMAN_APPROVE,
            A.HUMAN,
        )

    def test_invalid_event(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            "publish_now",
            A.HUMAN,
        )

    def test_invalid_actor(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            E.HUMAN_APPROVE,
            "unknown",
        )

    def test_invalid_context(self):
        self.assert_denied(
            S.PENDING_REVIEW,
            E.HUMAN_APPROVE,
            A.HUMAN,
            {},
        )

    def test_invalid_context_boolean(self):
        with self.assertRaises(
            AutopilotContractError
        ):
            TransitionContext(
                eligibility_confirmed=1
            )

    def test_invalid_review_status(self):
        with self.assertRaises(
            AutopilotContractError
        ):
            TransitionContext(
                review_status="unknown"
            )

    def test_result_serialization(self):
        result = self.transition(
            S.PENDING_REVIEW,
            E.AUTOMATIC_APPROVE,
            A.AUTOMATION,
        )

        payload = result.to_dict()

        self.assertEqual(
            payload["approval_origin"],
            "automation",
        )

        self.assertEqual(
            payload["new_state"],
            "approved",
        )

        json.dumps(payload, allow_nan=False)

    def test_wrong_actor_for_every_event(self):
        for event, rule in TRANSITION_RULES.items():
            expected_actor, states, _ = rule

            state = next(iter(states))

            for actor in A:
                if actor == expected_actor:
                    continue

                with self.subTest(
                    event=event,
                    actor=actor,
                ):
                    self.assert_denied(
                        state,
                        event,
                        actor,
                    )

    def test_disallowed_state_for_every_event(self):
        for event, rule in TRANSITION_RULES.items():
            actor, states, _ = rule

            for state in S:
                if state in states:
                    continue

                with self.subTest(
                    event=event,
                    state=state,
                ):
                    self.assert_denied(
                        state,
                        event,
                        actor,
                    )


if __name__ == "__main__":
    unittest.main()
