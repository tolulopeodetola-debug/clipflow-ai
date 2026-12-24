import unittest

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import select, func, create_engine
from sqlalchemy.orm import Session

import test_autopilot_deadline_service as fixtures

from app.models import (
    Workspace,
    ClipAsset,
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_deadline_service import (
    AutopilotDeadlineError,
    enroll_clip_for_review,
)

from app.services.autopilot_eligibility_service import (
    AutopilotEligibilityNotFoundError,
)


class TestAutopilotDeadlineResilience(unittest.TestCase):

    setUp = fixtures.TestAutopilotDeadlineService.setUp

    make_policy = (
        fixtures.TestAutopilotDeadlineService.make_policy
    )

    prepare_eligible_score = (
        fixtures.TestAutopilotDeadlineService
        .prepare_eligible_score
    )

    enroll = fixtures.TestAutopilotDeadlineService.enroll

    count = fixtures.TestAutopilotDeadlineService.count

    update_configuration = (
        fixtures.TestAutopilotDeadlineService
        .update_configuration
    )

    def assert_no_enrollment(self):

        self.assertEqual(
            self.count(ClipAutopilot), 0
        )

        self.assertEqual(
            self.count(AutopilotEvent), 0
        )

    def test_01_concurrent_enrollment(self):

        self.prepare_eligible_score()

        workspace_id = self.workspace.id
        clip_id = self.clip.id
        bind = self.db.get_bind()

        self.db.commit()

        barrier = Barrier(4, timeout=10)

        def worker():

            with Session(bind=bind) as session:

                barrier.wait()

                return enroll_clip_for_review(
                    session,
                    workspace_id=workspace_id,
                    clip_asset_id=clip_id,
                )

        with ThreadPoolExecutor(
            max_workers=4
        ) as executor:

            futures = [
                executor.submit(worker)
                for _ in range(4)
            ]

            results = [
                future.result(timeout=20)
                for future in futures
            ]

        self.assertEqual(
            sum(r["created"] for r in results),
            1,
        )

        self.assertEqual(
            len({
                r["lifecycle_id"]
                for r in results
            }),
            1,
        )

        self.assertEqual(
            len({
                r["review_deadline_at"]
                for r in results
            }),
            1,
        )

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_02_new_engine_preserves_deadline(self):

        self.prepare_eligible_score()

        first = self.enroll()

        workspace_id = self.workspace.id
        clip_id = self.clip.id
        database_url = self.db.get_bind().url

        self.db.commit()

        engine = create_engine(database_url)

        try:

            with Session(bind=engine) as session:

                second = enroll_clip_for_review(
                    session,
                    workspace_id=workspace_id,
                    clip_asset_id=clip_id,
                )

        finally:

            engine.dispose()

        self.assertFalse(second["created"])

        self.assertEqual(
            first["lifecycle_id"],
            second["lifecycle_id"],
        )

        self.assertEqual(
            first["review_started_at"],
            second["review_started_at"],
        )

        self.assertEqual(
            first["review_deadline_at"],
            second["review_deadline_at"],
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_03_audit_creation_failure_rolls_back(self):

        self.prepare_eligible_score()

        with patch(
            "app.services.autopilot_deadline_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected audit creation failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected audit creation failure",
            ):

                self.enroll()

        self.assert_no_enrollment()

    def test_04_serialization_failure_rolls_back(self):

        self.prepare_eligible_score()

        with patch(
            "app.services.autopilot_deadline_service.serialize_deadline",
            side_effect=RuntimeError(
                "Injected serialization failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Injected serialization failure",
            ):

                self.enroll()

        self.assert_no_enrollment()

    def test_05_retry_after_rollback(self):

        self.prepare_eligible_score()

        with patch(
            "app.services.autopilot_deadline_service.AutopilotEvent",
            side_effect=RuntimeError(
                "Injected failure"
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.enroll()

        self.assert_no_enrollment()

        result = self.enroll()

        self.assertTrue(result["created"])

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_06_expired_deadline_not_reset(self):

        self.prepare_eligible_score()

        past = (
            datetime.now(timezone.utc)
            - timedelta(hours=4)
        )

        # Use a subclass for deterministic enrollment.
        class EnrollmentClock(datetime):

            @classmethod
            def now(cls, tz=None):

                return cls.fromtimestamp(
                    past.timestamp(),
                    tz=timezone.utc,
                )

        with patch(
            "app.services.autopilot_deadline_service.datetime",
            EnrollmentClock,
        ):

            first = self.enroll()

        second = self.enroll()

        self.assertFalse(second["created"])

        self.assertEqual(
            first["review_deadline_at"],
            second["review_deadline_at"],
        )

        self.assertLess(
            datetime.fromisoformat(
                second["review_deadline_at"]
            ),
            datetime.now(timezone.utc),
        )

        self.assertEqual(
            second["state"],
            "pending_review",
        )

        self.assertFalse(
            second["automatic_approval_authorized"]
        )

    def test_07_policy_change_preserves_existing_deadline(self):

        self.prepare_eligible_score()

        first = self.enroll()

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        workspace_id = policy.workspace_id

        configuration = dict(
            policy.configuration
        )

        policy.is_active = False

        self.db.flush()

        self.db.add(
            AutopilotPolicy(
                workspace_id=workspace_id,
                name="Replacement policy",
                version=policy.version + 1,
                configuration=configuration,
                is_active=True,
            )
        )

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.db.expire_all()

        lifecycle = self.db.get(
            ClipAutopilot,
            first["lifecycle_id"],
        )

        self.assertEqual(
            lifecycle.policy_id,
            first["policy_id"],
        )

        deadline = lifecycle.review_deadline_at

        if deadline.tzinfo is None:

            deadline = deadline.replace(
                tzinfo=timezone.utc
            )

        self.assertEqual(
            deadline.isoformat(),
            first["review_deadline_at"],
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_08_manual_hold_prevents_reenrollment(self):

        self.prepare_eligible_score()

        first = self.enroll()

        lifecycle = self.db.get(
            ClipAutopilot,
            first["lifecycle_id"],
        )

        lifecycle.state = "held"

        lifecycle.human_hold_active = True

        lifecycle.held_at = datetime.now(
            timezone.utc
        )

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.db.refresh(lifecycle)

        self.assertEqual(
            lifecycle.state,
            "held",
        )

        self.assertTrue(
            lifecycle.human_hold_active
        )

    def test_09_rejection_prevents_reenrollment(self):

        self.prepare_eligible_score()

        self.enroll()

        self.clip.review_status = "rejected"

        self.db.commit()

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.count(ClipAutopilot), 1
        )

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_10_cross_workspace_enrollment(self):

        self.prepare_eligible_score()

        other = Workspace(
            name="Isolated workspace",
            slug="deadline-isolation-test",
        )

        self.db.add(other)

        self.db.commit()

        other_id = other.id
        clip_id = self.clip.id
        bind = self.db.get_bind()

        self.db.commit()

        with Session(bind=bind) as session:

            with self.assertRaises(
                AutopilotEligibilityNotFoundError
            ):

                enroll_clip_for_review(
                    session,
                    workspace_id=other_id,
                    clip_asset_id=clip_id,
                )

        self.assert_no_enrollment()

    def test_11_disabled_policy_prevents_reenrollment(self):

        self.prepare_eligible_score()

        self.enroll()

        self.update_configuration(
            enabled=False
        )

        with self.assertRaises(
            AutopilotDeadlineError
        ):

            self.enroll()

        self.assertEqual(
            self.count(AutopilotEvent), 1
        )

    def test_12_no_review_decision_created(self):

        self.prepare_eligible_score()

        before = self.count(
            ReviewDecision
        )

        self.enroll()

        after = self.count(
            ReviewDecision
        )

        self.assertEqual(before, after)

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            "pending_review",
        )


if __name__ == "__main__":
    unittest.main()
