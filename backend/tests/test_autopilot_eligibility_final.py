import copy
import unittest

from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from datetime import datetime, timezone

from sqlalchemy import select

import test_autopilot_eligibility_service as fixtures

from app.models import (
    Workspace,
    AutopilotPolicy,
    ClipAutopilot,
)

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringAssessment,
    ScoringInput,
)

from app.services.scoring_calculator import (
    calculate_weighted_scores,
)

from app.services.scoring_evaluator import (
    evaluate_scoring,
)

from app.services.scoring_policy_service import (
    get_policy_configuration,
    get_policy_snapshot,
)

from app.services.autopilot_config import (
    get_default_autopilot_configuration,
    calculate_review_window_minutes,
)

from app.services.autopilot_eligibility_service import (
    AutopilotEligibilityNotFoundError,
)


class TestFinalAutopilotEligibility(unittest.TestCase):

    setUp = fixtures.TestAutopilotEligibilityService.setUp

    evaluate = fixtures.TestAutopilotEligibilityService.evaluate

    make_policy = fixtures.TestAutopilotEligibilityService.make_policy

    make_lifecycle = fixtures.TestAutopilotEligibilityService.make_lifecycle

    def prepare_eligible_score(
        self,
        value=95,
        confidence=95,
    ):

        self.make_policy()

        sources = {
            "engagement": "transcript",
            "virality": "transcript",
            "trending": "trend_data",
            "views": "historical_analytics",
            "retention": "transcript",
            "hook": "transcript",
            "audience_relevance": "audience_profile",
            "uniqueness": "duplicate_analysis",
        }

        dimensions = {}

        for name in SCORING_DIMENSIONS:

            dimensions[name] = {
                "score": value,
                "confidence": confidence,
                "reasoning": "Synthetic integration test.",
                "evidence": [
                    {
                        "source": sources[name],
                        "description": (
                            "Synthetic evidence for "
                            + name
                        ),
                        "reference": (
                            "opening:1"
                            if name == "hook"
                            else "transcript:1"
                            if name in {
                                "engagement",
                                "virality",
                                "retention",
                            }
                            else f"test:{name}"
                        ),
                    }
                ],
            }

        assessment = ScoringAssessment.model_validate({
            "scoring_stage": "final",
            "dimensions": dimensions,
            "reasoning": "Synthetic integration test.",
            "model_name": "synthetic-test",
            "scoring_engine_version": "1.0",
        })

        configuration = get_policy_configuration(
            self.scoring_policy
        )

        weighted = calculate_weighted_scores(
            assessment,
            configuration,
        )

        from app.models import Candidate

        candidate = self.db.get(
            Candidate,
            self.clip.candidate_id,
        )

        scoring_input = ScoringInput(
            workspace_id=self.workspace.id,
            source_candidate_id=(
                candidate.source_candidate_id
            ),
            scoring_stage="final",
            title=self.clip.title,
            transcript="Synthetic test transcript.",
            start_seconds=candidate.start_seconds,
            end_seconds=candidate.end_seconds,
            clip_asset_id=self.clip.id,
            quality_status=self.clip.quality_status,
        )

        evaluation = evaluate_scoring(
            scoring_input,
            assessment,
            configuration,
        )

        self.score.evidence = {
            "schema_version": "1.0",
            "dimensions": assessment.model_dump(
                mode="json"
            )["dimensions"],
            "evidence_coverage": (
                weighted.evidence_coverage
            ),
            "available_dimensions": (
                weighted.available_dimensions
            ),
            "missing_dimensions": (
                weighted.missing_dimensions
            ),
            "score_contributions": (
                weighted.score_contributions
            ),
            "confidence_contributions": (
                weighted.confidence_contributions
            ),
            "execution_metadata": {},
        }

        for name in SCORING_DIMENSIONS:

            setattr(
                self.score,
                f"{name}_score",
                assessment.dimensions[name].score,
            )

        self.score.overall_score = (
            weighted.overall_score
        )

        self.score.confidence_score = (
            weighted.confidence_score
        )

        self.score.eligibility_status = (
            evaluation.eligibility_status.value
        )

        self.score.blockers = list(
            evaluation.blockers
        )

        self.score.reasoning = assessment.reasoning

        self.score.model_name = assessment.model_name

        self.score.scoring_engine_version = (
            assessment.scoring_engine_version
        )

        self.score.policy_snapshot = (
            get_policy_snapshot(self.scoring_policy)
        )

        self.db.commit()

    def mutate_evidence(self, operation):

        evidence = copy.deepcopy(
            self.score.evidence
        )

        operation(evidence)

        self.score.evidence = evidence

        self.db.commit()

    def assert_score_blocked(self):

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "stored_score_validation_failed",
            result.blockers,
        )

    def test_01_positive_eligibility(self):

        self.prepare_eligible_score()

        result = self.evaluate()

        self.assertTrue(
            result.score_validation_passed,
            result.blockers,
        )

        self.assertTrue(
            result.media_validation_passed
        )

        self.assertTrue(
            result.eligible,
            result.blockers,
        )

        self.assertEqual(result.blockers, ())

    def test_02_eligible_does_not_authorize_approval(self):

        self.prepare_eligible_score()

        result = self.evaluate().to_dict()

        self.assertTrue(result["eligible"])

        self.assertFalse(
            result["automatic_approval_authorized"]
        )

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_03_manipulated_overall_score(self):

        self.prepare_eligible_score()

        self.score.overall_score = 99

        self.db.commit()

        self.assert_score_blocked()

    def test_04_manipulated_confidence(self):

        self.prepare_eligible_score()

        self.score.confidence_score = 99

        self.db.commit()

        self.assert_score_blocked()

    def test_05_manipulated_dimension(self):

        self.prepare_eligible_score()

        self.score.engagement_score = 99

        self.db.commit()

        self.assert_score_blocked()

    def test_06_missing_dimension(self):

        self.prepare_eligible_score()

        self.mutate_evidence(
            lambda evidence: evidence[
                "dimensions"
            ].pop("trending")
        )

        self.assert_score_blocked()

    def test_07_missing_evidence(self):

        self.prepare_eligible_score()

        self.mutate_evidence(
            lambda evidence: evidence[
                "dimensions"
            ]["trending"].update({
                "evidence": [],
            })
        )

        self.assert_score_blocked()

    def test_08_wrong_evidence_source(self):

        self.prepare_eligible_score()

        def mutate(evidence):

            evidence["dimensions"]["trending"][
                "evidence"
            ][0]["source"] = "quality_control"

        self.mutate_evidence(mutate)

        self.assert_score_blocked()

    def test_09_duplicate_evidence_reference(self):

        self.prepare_eligible_score()

        def mutate(evidence):

            items = evidence["dimensions"][
                "engagement"
            ]["evidence"]

            items.append(
                copy.deepcopy(items[0])
            )

        self.mutate_evidence(mutate)

        self.assert_score_blocked()

    def test_10_manipulated_evidence_coverage(self):

        self.prepare_eligible_score()

        self.mutate_evidence(
            lambda evidence: evidence.update({
                "evidence_coverage": 50,
            })
        )

        self.assert_score_blocked()

    def test_11_manipulated_weighted_contribution(self):

        self.prepare_eligible_score()

        self.mutate_evidence(
            lambda evidence: evidence[
                "score_contributions"
            ].update({
                "engagement": 99,
            })
        )

        self.assert_score_blocked()

    def test_12_invalid_policy_snapshot(self):

        self.prepare_eligible_score()

        snapshot = copy.deepcopy(
            self.score.policy_snapshot
        )

        snapshot["version"] = 999

        self.score.policy_snapshot = snapshot

        self.db.commit()

        self.assert_score_blocked()

    def test_13_below_threshold_score(self):

        self.prepare_eligible_score(value=50)

        result = self.evaluate()

        self.assertTrue(
            result.score_validation_passed
        )

        self.assertFalse(result.eligible)

        self.assertIn(
            "revalidated_score_not_eligible",
            result.blockers,
        )

    def test_14_below_threshold_confidence(self):

        self.prepare_eligible_score(
            confidence=40
        )

        result = self.evaluate()

        self.assertTrue(
            result.score_validation_passed
        )

        self.assertFalse(result.eligible)

    def test_15_human_rejection_overrides_score(self):

        self.prepare_eligible_score()

        self.clip.review_status = "rejected"

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "human_rejected",
            result.blockers,
        )

    def test_16_manual_hold_overrides_score(self):

        self.prepare_eligible_score()

        policy = self.db.scalars(
            select(AutopilotPolicy)
        ).one()

        self.make_lifecycle(
            policy,
            state="held",
            human_hold_active=True,
            held_at=datetime.now(timezone.utc),
        )

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "human_hold_active",
            result.blockers,
        )

    def test_17_absolute_media_path(self):

        self.prepare_eligible_score()

        self.clip.clip_path = "/tmp/invalid.mp4"

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_path_invalid",
            result.blockers,
        )

    def test_18_path_traversal(self):

        self.prepare_eligible_score()

        self.clip.clip_path = "../invalid.mp4"

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_path_invalid",
            result.blockers,
        )

    def test_19_missing_media(self):

        self.prepare_eligible_score()

        original = Path(self.clip.clip_path)

        self.clip.clip_path = str(
            original.with_name(
                f"{uuid4()}.mp4"
            )
        )

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_file_missing",
            result.blockers,
        )

    def test_20_media_size_mismatch(self):

        self.prepare_eligible_score()

        self.clip.file_size_bytes += 1

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_file_size_mismatch",
            result.blockers,
        )

    def test_21_wrong_media_format(self):

        self.prepare_eligible_score()

        self.clip.clip_path = str(
            Path(self.clip.clip_path).with_suffix(
                ".txt"
            )
        )

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_format_invalid",
            result.blockers,
        )

    def test_22_wrong_processing_directory(self):

        self.prepare_eligible_score()

        self.clip.clip_path = (
            "storage/processing_results/"
            f"{uuid4()}/attempt_1/assets/clip.mp4"
        )

        self.db.commit()

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "media_path_outside_expected_directory",
            result.blockers,
        )

    def test_23_cross_workspace_clip_access(self):

        other = Workspace(
            name="Isolated test workspace",
            slug=f"test-{uuid4()}",
        )

        self.db.add(other)

        self.db.commit()

        with self.assertRaises(
            AutopilotEligibilityNotFoundError
        ):

            self.evaluate(
                workspace_id=other.id
            )

    def test_24_cross_workspace_lifecycle_policy(self):

        self.prepare_eligible_score()

        other = Workspace(
            name="Isolated test workspace",
            slug=f"test-{uuid4()}",
        )

        self.db.add(other)

        self.db.commit()

        foreign_policy = self.make_policy(
            workspace_id=other.id
        )

        self.make_lifecycle(foreign_policy)

        result = self.evaluate()

        self.assertFalse(result.eligible)

        self.assertIn(
            "lifecycle_workspace_mismatch",
            result.blockers,
        )

    def test_25_eligible_review_window(self):

        self.prepare_eligible_score()

        result = self.evaluate()

        self.assertTrue(result.eligible)

        minutes = calculate_review_window_minutes(
            overall_score=result.overall_score,
            eligibility_status=(
                result.scoring_eligibility_status
            ),
            configuration=(
                get_default_autopilot_configuration()
            ),
        )

        self.assertEqual(minutes, 30)

    def test_26_positive_evaluation_is_read_only(self):

        self.prepare_eligible_score()

        before = self.clip.review_status

        result = self.evaluate()

        self.assertTrue(result.eligible)

        self.assertEqual(
            self.clip.review_status,
            before,
        )

        self.assertFalse(self.db.new)
        self.assertFalse(self.db.dirty)
        self.assertFalse(self.db.deleted)

        self.assertIsNone(
            self.db.scalars(
                select(ClipAutopilot)
            ).first()
        )


if __name__ == "__main__":
    unittest.main()
