import copy
import unittest

from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import select, func

from app.models import (
    Candidate,
    ClipAsset,
    ClipScore,
    ProcessingJob,
    ScoringPolicy,
    Video,
)

from app.services.scoring_contracts import (
    ScoringInput,
)

from app.services.scoring_policy_service import (
    ensure_default_policy,
    get_policy_configuration,
)

from app.services.pipeline_scoring_service import (
    PipelineScore,
)

from app.services.job_scoring_persistence import (
    persist_job_scores,
)

from app.services import (
    job_completion_service as completion,
    clip_persistence_service as persistence,
)

import test_clip_persistence_service as clip_tests
import test_scoring_engine as engine_tests


class JobScoringPersistenceTests(unittest.TestCase):

    def setUp(self):

        fixture_classes = [
            item
            for item in vars(clip_tests).values()
            if isinstance(item, type)
            and issubclass(item, unittest.TestCase)
            and item.__module__ == clip_tests.__name__
            and hasattr(item, "test_successful_import")
        ]

        self.assertEqual(
            len(fixture_classes),
            1,
        )

        self.fixture = fixture_classes[0]()

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        if hasattr(self.fixture, "tearDown"):

            self.addCleanup(
                self.fixture.tearDown
            )

        self.Session = self.fixture.Session

        self.job_id = self.fixture.job_id

        self.result = self.fixture.result

        self.asset_id = str(uuid4())

        self.result["clips"][0][
            "clip_asset_id"
        ] = self.asset_id

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            video = db.get(
                Video,
                job.video_id,
            )

            self.workspace_id = video.workspace_id

            policy = db.scalar(
                select(ScoringPolicy).where(
                    ScoringPolicy.workspace_id
                    == self.workspace_id,
                    ScoringPolicy.is_active.is_(True),
                )
            )

            if policy is None:

                policy = ensure_default_policy(
                    db,
                    self.workspace_id,
                )

            self.policy_id = policy.id

            self.policy_version = policy.version

            self.configuration = (
                get_policy_configuration(policy)
            )

            db.commit()

        engine_fixture = (
            engine_tests.ScoringEngineTests()
        )

        engine_fixture.setUp()

        self.addCleanup(
            engine_fixture.doCleanups
        )

        engine_fixture.configuration = (
            self.configuration
        )

        candidate = self.fixture.candidate

        for stage in (
            "preliminary",
            "final",
        ):

            template = getattr(
                engine_fixture,
                stage,
            )

            data = template.model_dump()

            data.update(
                workspace_id=self.workspace_id,
                source_candidate_id=(
                    candidate["candidate_id"]
                ),
                title=candidate["title"],
                start_seconds=float(
                    candidate["start"]
                ),
                end_seconds=float(
                    candidate["end"]
                ),
                clip_asset_id=(
                    self.asset_id
                    if stage == "final"
                    else None
                ),
                quality_status=(
                    "passed"
                    if stage == "final"
                    else None
                ),
            )

            scoring_input = (
                ScoringInput.model_validate(data)
            )

            execution = engine_fixture.run_scoring(
                scoring_input,
                missing=(
                    "trending",
                    "views",
                    "audience_relevance",
                    "uniqueness",
                ),
            )

            scored = PipelineScore(
                policy_id=self.policy_id,
                policy_version=self.policy_version,
                scoring_input=scoring_input,
                result=execution,
            )

            self.result[f"{stage}_scoring"] = {
                "schema_version": "1.0",
                "scoring_stage": stage,
                "policy_id": self.policy_id,
                "policy_version": self.policy_version,
                "status": "completed",
                "scores": [
                    scored.to_dict(),
                ],
                "failures": [],
                "summary": {
                    "requested": 1,
                    "scored": 1,
                    "failed": 0,
                    "skipped": 0,
                },
            }

        self.fixture.save_result()

    def counts(self):

        with self.Session() as db:

            return tuple(
                db.scalar(
                    select(func.count())
                    .select_from(model)
                )
                for model in (
                    Candidate,
                    ClipAsset,
                    ClipScore,
                )
            )

    def complete(self):

        self.fixture.save_result()

        return completion.complete_job_with_assets(
            self.job_id
        )

    def assert_rolled_back(self):

        self.assertEqual(
            self.counts(),
            (0, 0, 0),
        )

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            self.assertEqual(
                job.status,
                "running",
            )

            self.assertEqual(
                job.progress,
                99,
            )

    def test_complete_job_with_both_scores(self):

        response = self.complete()

        self.assertEqual(
            response["status"],
            "completed",
        )

        self.assertEqual(
            self.counts(),
            (1, 1, 2),
        )

    def test_reserved_asset_identity_persisted(self):

        self.complete()

        with self.Session() as db:

            asset = db.scalar(
                select(ClipAsset)
            )

            self.assertEqual(
                asset.id,
                self.asset_id,
            )

    def test_final_score_asset_relationship(self):

        self.complete()

        with self.Session() as db:

            score = db.scalar(
                select(ClipScore).where(
                    ClipScore.scoring_stage == "final"
                )
            )

            self.assertEqual(
                score.clip_asset_id,
                self.asset_id,
            )

    def test_preliminary_has_no_asset(self):

        self.complete()

        with self.Session() as db:

            score = db.scalar(
                select(ClipScore).where(
                    ClipScore.scoring_stage
                    == "preliminary"
                )
            )

            self.assertIsNone(
                score.clip_asset_id
            )

    def test_missing_evidence_preserved(self):

        self.complete()

        with self.Session() as db:

            scores = db.scalars(
                select(ClipScore)
            ).all()

            for score in scores:

                self.assertIsNone(
                    score.overall_score
                )

                self.assertIsNone(
                    score.confidence_score
                )

                self.assertNotEqual(
                    score.eligibility_status,
                    "eligible",
                )

    def test_policy_preserved(self):

        self.complete()

        with self.Session() as db:

            scores = db.scalars(
                select(ClipScore)
            ).all()

            for score in scores:

                self.assertEqual(
                    score.policy_id,
                    self.policy_id,
                )

    def test_review_status_unchanged(self):

        self.complete()

        with self.Session() as db:

            asset = db.get(
                ClipAsset,
                self.asset_id,
            )

            self.assertEqual(
                asset.review_status,
                "pending_review",
            )

    def test_invalid_final_score_rolls_back_all(self):

        self.result["final_scoring"]["scores"][0][
            "result"
        ]["clip_asset_id"] = str(uuid4())

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_invalid_policy_version_rolls_back(self):

        self.result["final_scoring"][
            "policy_version"
        ] += 1

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_duplicate_score_rolls_back(self):

        scores = self.result[
            "preliminary_scoring"
        ]["scores"]

        scores.append(
            copy.deepcopy(scores[0])
        )

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_invalid_batch_stage_rolls_back(self):

        self.result["final_scoring"][
            "scoring_stage"
        ] = "preliminary"

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_invalid_schema_version_rolls_back(self):

        self.result["final_scoring"][
            "schema_version"
        ] = "999"

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_unknown_candidate_rolls_back(self):

        payload = self.result[
            "preliminary_scoring"
        ]["scores"][0]

        payload["scoring_input"][
            "source_candidate_id"
        ] = "unknown-candidate"

        payload["result"][
            "source_candidate_id"
        ] = "unknown-candidate"

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_invalid_reserved_identity_rolls_back(self):

        self.result["clips"][0][
            "clip_asset_id"
        ] = "invalid-uuid"

        with self.assertRaises(ValueError):

            self.complete()

        self.assert_rolled_back()

    def test_failed_scoring_preserves_assets(self):

        batch = self.result["final_scoring"]

        batch["scores"] = []

        batch["status"] = "failed"

        batch["failures"] = [{
            "source_candidate_id": (
                self.fixture.source_id
            ),
            "clip_asset_id": self.asset_id,
            "category": "provider_retryable",
            "retryable": True,
            "message": "Mock provider unavailable.",
        }]

        batch["summary"].update(
            scored=0,
            failed=1,
        )

        self.complete()

        self.assertEqual(
            self.counts(),
            (1, 1, 1),
        )

    def test_legacy_artifact_compatible(self):

        self.result.pop(
            "preliminary_scoring"
        )

        self.result.pop(
            "final_scoring"
        )

        self.complete()

        self.assertEqual(
            self.counts(),
            (1, 1, 0),
        )

    def test_commit_failure_rolls_back_scores(self):

        with patch(
            "sqlalchemy.orm.Session.commit",
            side_effect=RuntimeError(
                "Simulated commit failure."
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.complete()

        self.assert_rolled_back()

    def test_no_duplicate_scores_on_reimport(self):

        self.complete()

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            persistence.persist_processing_result(
                db,
                job,
                self.result,
            )

            persist_job_scores(
                db,
                job,
                self.result,
            )

            db.commit()

        self.assertEqual(
            self.counts(),
            (1, 1, 2),
        )

    def test_reserved_identity_conflict_rejected(self):

        self.complete()

        self.result["clips"][0][
            "clip_asset_id"
        ] = str(uuid4())

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            with self.assertRaises(ValueError):

                persistence.persist_processing_result(
                    db,
                    job,
                    self.result,
                )

            db.rollback()

        self.assertEqual(
            self.counts(),
            (1, 1, 2),
        )

    def test_no_provider_request_during_completion(self):

        with patch(
            "app.services.scoring_engine.request_ai_assessment",
            side_effect=AssertionError(
                "Unexpected scoring provider request."
            ),
        ) as provider:

            self.complete()

            provider.assert_not_called()


if __name__ == "__main__":

    unittest.main()
