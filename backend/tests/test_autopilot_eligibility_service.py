from isolated_data import copy_fixture
import tempfile
import unittest

from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.orm import Session

from app.models import (
    Workspace,
    ClipAsset,
    ClipScore,
    ScoringPolicy,
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotEvent,
    ReviewDecision,
)

from app.services.autopilot_config import (
    get_default_autopilot_configuration,
)

from app.services.autopilot_eligibility_service import (
    AutopilotEligibilityError,
    AutopilotEligibilityNotFoundError,
    evaluate_autopilot_eligibility,
)





class TestAutopilotEligibilityService(
    unittest.TestCase
):

    def setUp(self):

        self.temp_dir = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.temp_dir.cleanup
        )

        self.database = (
            Path(self.temp_dir.name)
            / "eligibility.sqlite3"
        )

        copy_fixture(self, self.database, "head")

        self.engine = create_engine(
            f"sqlite:///{self.database}"
        )

        self.addCleanup(
            self.engine.dispose
        )

        @event.listens_for(
            self.engine,
            "connect",
        )
        def enable_foreign_keys(
            connection,
            record,
        ):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        self.db = Session(
            self.engine,
            expire_on_commit=False,
        )

        self.addCleanup(self.db.close)

        self.workspace = self.db.scalars(
            select(Workspace)
        ).one()

        self.score = self.db.scalars(
            select(ClipScore).where(
                ClipScore.scoring_stage == "final"
            )
        ).one()

        self.clip = self.db.get(
            ClipAsset,
            self.score.clip_asset_id,
        )

        self.scoring_policy = self.db.get(
            ScoringPolicy,
            self.score.policy_id,
        )


    def evaluate(self, **overrides):

        values = {
            "workspace_id": self.workspace.id,
            "clip_asset_id": self.clip.id,
        }

        values.update(overrides)

        return evaluate_autopilot_eligibility(
            self.db,
            **values,
        )

    def make_policy(self, **overrides):

        values = {
            "workspace_id": self.workspace.id,
            "configuration": (
                get_default_autopilot_configuration()
                .to_dict()
            ),
        }

        values.update(overrides)

        policy = AutopilotPolicy(**values)

        self.db.add(policy)
        self.db.commit()

        return policy

    def make_lifecycle(
        self,
        policy,
        **overrides,
    ):

        values = {
            "clip_asset_id": self.clip.id,
            "policy_id": policy.id,
            "score_id": self.score.id,
        }

        values.update(overrides)

        lifecycle = ClipAutopilot(**values)

        self.db.add(lifecycle)
        self.db.commit()

        return lifecycle

    def count(self, model):

        return self.db.scalar(
            select(func.count())
            .select_from(model)
        )

    def test_01_invalid_workspace_id(self):

        with self.assertRaises(
            AutopilotEligibilityError
        ):

            self.evaluate(
                workspace_id="invalid"
            )

    def test_02_invalid_clip_id(self):

        with self.assertRaises(
            AutopilotEligibilityError
        ):

            self.evaluate(
                clip_asset_id="invalid"
            )

    def test_03_unknown_workspace(self):

        with self.assertRaises(
            AutopilotEligibilityNotFoundError
        ):

            self.evaluate(
                workspace_id=str(uuid4())
            )

    def test_04_unknown_clip(self):

        with self.assertRaises(
            AutopilotEligibilityNotFoundError
        ):

            self.evaluate(
                clip_asset_id=str(uuid4())
            )

    def test_05_missing_autopilot_policy(self):

        result = self.evaluate()

        self.assertIn(
            "autopilot_policy_missing",
            result.blockers,
        )

    def test_06_active_policy_resolved(self):

        policy = self.make_policy()

        result = self.evaluate()

        self.assertEqual(
            result.policy_id,
            policy.id,
        )

        self.assertNotIn(
            "autopilot_policy_missing",
            result.blockers,
        )

    def test_07_inactive_policy_not_selected(self):

        self.make_policy(
            is_active=False
        )

        self.assertIn(
            "autopilot_policy_missing",
            self.evaluate().blockers,
        )

    def test_08_invalid_configuration(self):

        self.make_policy(
            configuration={}
        )

        self.assertIn(
            "autopilot_configuration_invalid",
            self.evaluate().blockers,
        )

    def test_09_disabled_autopilot(self):

        payload = (
            get_default_autopilot_configuration()
            .to_dict()
        )

        payload["enabled"] = False

        self.make_policy(
            configuration=payload
        )

        self.assertIn(
            "autopilot_disabled",
            self.evaluate().blockers,
        )

    def test_10_mandatory_human_review(self):

        payload = (
            get_default_autopilot_configuration()
            .to_dict()
        )

        payload["human_review_required"] = True

        payload["automatic_approval_enabled"] = False

        self.make_policy(
            configuration=payload
        )

        result = self.evaluate()

        self.assertIn(
            "mandatory_human_review",
            result.warnings,
        )

        self.assertIn(
            "automatic_approval_disabled",
            result.warnings,
        )

    def test_11_automatic_handoff_disabled(self):

        payload = (
            get_default_autopilot_configuration()
            .to_dict()
        )

        payload[
            "automatic_queue_handoff_enabled"
        ] = False

        self.make_policy(
            configuration=payload
        )

        self.assertIn(
            "automatic_queue_handoff_disabled",
            self.evaluate().warnings,
        )

    def test_12_active_scoring_policy_resolved(self):

        self.assertEqual(
            self.evaluate().scoring_policy_id,
            self.scoring_policy.id,
        )

    def test_13_final_score_resolved(self):

        self.assertEqual(
            self.evaluate().score_id,
            self.score.id,
        )

    def test_14_blocked_final_score(self):

        self.assertIn(
            "final_score_not_eligible",
            self.evaluate().blockers,
        )

    def test_15_missing_overall_score(self):

        self.assertIn(
            "overall_score_missing",
            self.evaluate().blockers,
        )

    def test_16_missing_confidence(self):

        self.assertIn(
            "confidence_score_missing",
            self.evaluate().blockers,
        )

    def test_17_stored_scoring_blockers(self):

        self.assertIn(
            "stored_scoring_blockers",
            self.evaluate().blockers,
        )

    def test_18_missing_active_scoring_policy(self):

        self.scoring_policy.is_active = False

        self.db.commit()

        self.assertIn(
            "scoring_policy_missing",
            self.evaluate().blockers,
        )

    def test_19_unscored_clip(self):

        clip = self.db.scalars(
            select(ClipAsset)
            .where(
                ClipAsset.id != self.clip.id
            )
            .order_by(ClipAsset.id)
        ).first()

        result = self.evaluate(
            clip_asset_id=clip.id
        )

        self.assertIn(
            "current_final_score_missing",
            result.blockers,
        )

    def test_20_rejected_clip(self):

        self.clip.review_status = "rejected"

        self.db.commit()

        self.assertIn(
            "human_rejected",
            self.evaluate().blockers,
        )

    def test_21_failed_quality(self):

        self.clip.quality_status = "failed"

        self.clip.review_status = "not_ready"

        self.db.commit()

        self.assertIn(
            "quality_not_accepted",
            self.evaluate().blockers,
        )

    def test_22_quality_warnings(self):

        self.clip.quality_status = (
            "passed_with_warnings"
        )

        self.db.commit()

        self.assertIn(
            "quality_passed_with_warnings",
            self.evaluate().warnings,
        )

    def test_23_not_ready_review_status(self):

        self.clip.review_status = "not_ready"

        self.db.commit()

        self.assertIn(
            "review_status_not_accepted",
            self.evaluate().blockers,
        )

    def test_24_existing_lifecycle_resolved(self):

        policy = self.make_policy()

        lifecycle = self.make_lifecycle(
            policy
        )

        self.assertEqual(
            self.evaluate().lifecycle_id,
            lifecycle.id,
        )

    def test_25_rejected_lifecycle(self):

        policy = self.make_policy()

        self.make_lifecycle(
            policy,
            state="rejected",
        )

        self.assertIn(
            "lifecycle_rejected",
            self.evaluate().blockers,
        )

    def test_26_active_manual_hold(self):

        from datetime import datetime, timezone

        policy = self.make_policy()

        self.make_lifecycle(
            policy,
            state="held",
            human_hold_active=True,
            held_at=datetime.now(timezone.utc),
        )

        self.assertIn(
            "human_hold_active",
            self.evaluate().blockers,
        )

    def test_27_outdated_lifecycle_policy(self):

        old = self.make_policy()

        self.make_lifecycle(old)

        old.is_active = False

        self.db.commit()

        self.make_policy(
            version=2
        )

        self.assertIn(
            "lifecycle_policy_outdated",
            self.evaluate().blockers,
        )

    def test_28_preliminary_score_reference_rejected(self):

        policy = self.make_policy()

        preliminary = self.db.scalars(
            select(ClipScore).where(
                ClipScore.scoring_stage
                == "preliminary"
            )
        ).one()

        self.make_lifecycle(
            policy,
            score_id=preliminary.id,
        )

        self.assertIn(
            "lifecycle_score_mismatch",
            self.evaluate().blockers,
        )

    def test_29_missing_scoring_evidence(self):

        self.score.evidence = {}

        self.db.commit()

        self.assertIn(
            "scoring_evidence_missing",
            self.evaluate().blockers,
        )

    def test_30_result_serialization(self):

        result = self.evaluate().to_dict()

        self.assertEqual(
            result["schema_version"],
            "1.0",
        )

        self.assertIsInstance(
            result["blockers"],
            list,
        )

        self.assertTrue(
            result["evaluation_complete"]
        )

    def test_31_no_automatic_authorization(self):

        result = self.evaluate().to_dict()

        self.assertFalse(result["eligible"])

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_32_evaluation_creates_no_records(self):

        models = (
            AutopilotPolicy,
            ClipAutopilot,
            AutopilotEvent,
            ReviewDecision,
            ClipScore,
        )

        before = {
            model.__name__: self.count(model)
            for model in models
        }

        self.evaluate()

        after = {
            model.__name__: self.count(model)
            for model in models
        }

        self.assertEqual(before, after)

        self.assertFalse(self.db.new)

        self.assertFalse(self.db.dirty)

        self.assertFalse(self.db.deleted)

    def test_33_review_status_preserved(self):

        before = self.clip.review_status

        self.evaluate()

        self.db.refresh(self.clip)

        self.assertEqual(
            self.clip.review_status,
            before,
        )

    def test_34_scoring_status_preserved(self):

        before = self.score.eligibility_status

        self.evaluate()

        self.db.refresh(self.score)

        self.assertEqual(
            self.score.eligibility_status,
            before,
        )

    def test_35_repeat_evaluation_consistent(self):

        first = self.evaluate().to_dict()

        second = self.evaluate().to_dict()

        self.assertEqual(first, second)

    def test_36_preliminary_pass_cannot_authorize(self):

        self.make_policy()

        # Synthetic score for structural testing only.
        self.score.eligibility_status = "eligible"
        self.score.overall_score = 95
        self.score.confidence_score = 95
        self.score.blockers = []
        self.score.evidence = {
            "synthetic": True,
        }

        self.db.commit()

        result = self.evaluate()

        self.assertIn(
            "stored_score_validation_failed",
            result.blockers,
        )

        self.assertFalse(
            result.score_validation_passed
        )

        self.assertFalse(
            result.preliminary_checks_passed
        )

        self.assertFalse(result.eligible)

        self.assertFalse(
            result.to_dict()[
                "automatic_approval_authorized"
            ]
        )


if __name__ == "__main__":

    unittest.main()
