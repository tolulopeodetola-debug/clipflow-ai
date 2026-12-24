import copy
import unittest

from dataclasses import replace
from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from isolated_data import template

from app.models import (
    Workspace,
    Video,
    ProcessingJob,
    Candidate,
    ClipAsset,
    ClipScore,
    ScoringPolicy,
)

from app.services.scoring_contracts import (
    ScoringInput,
)

from app.services.scoring_policy_service import (
    get_policy_configuration,
    get_policy_snapshot,
)

from app.services.scoring_persistence_service import (
    persist_scoring_result,
    ScoringOwnershipError,
    ScoringConsistencyError,
    ScoringPersistenceConflictError,
)

import test_scoring_engine as engine_tests


class ScoringPersistenceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        engine = create_engine(f"sqlite:///file:{template("0008")}?mode=ro&uri=true")
        cls.addClassCleanup(engine.dispose)
        with Session(engine) as source:
            asset = source.execute(
                select(ClipAsset).where(
                    ClipAsset.quality_status == "passed"
                )
            ).scalars().first()

            if asset is None:
                raise RuntimeError(
                    "A passed clip asset is required."
                )

            candidate = source.get(
                Candidate,
                asset.candidate_id,
            )

            job = source.get(
                ProcessingJob,
                candidate.processing_job_id,
            )

            video = source.get(
                Video,
                job.video_id,
            )

            workspace = source.get(
                Workspace,
                video.workspace_id,
            )

            policy = source.execute(
                select(ScoringPolicy).where(
                    ScoringPolicy.workspace_id == workspace.id,
                    ScoringPolicy.is_active.is_(True),
                )
            ).scalar_one()

            cls.fixture_rows = []

            for record in (
                workspace,
                video,
                job,
                candidate,
                asset,
                policy,
            ):

                values = {
                    column.name: copy.deepcopy(
                        getattr(record, column.name)
                    )
                    for column in record.__table__.columns
                }

                cls.fixture_rows.append(
                    (type(record), values)
                )

            cls.workspace_id = workspace.id
            cls.video_id = video.id
            cls.job_id = job.id
            cls.candidate_id = candidate.id
            cls.asset_id = asset.id
            cls.policy_id = policy.id

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        @event.listens_for(self.engine, "connect")
        def configure_sqlite(connection, record):

            connection.isolation_level = None

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        @event.listens_for(self.engine, "begin")
        def begin_transaction(connection):

            connection.exec_driver_sql("BEGIN")

        ClipScore.metadata.create_all(
            self.engine
        )

        self.db = Session(
            self.engine,
            expire_on_commit=False,
        )

        for model, values in self.fixture_rows:

            self.db.add(
                model(**copy.deepcopy(values))
            )

            self.db.flush()

        self.db.commit()

        self.candidate = self.db.get(
            Candidate,
            self.candidate_id,
        )

        self.asset = self.db.get(
            ClipAsset,
            self.asset_id,
        )

        self.policy = self.db.get(
            ScoringPolicy,
            self.policy_id,
        )

        self.configuration = (
            get_policy_configuration(
                self.policy
            )
        )

        self.scoring_fixture = (
            engine_tests.ScoringEngineTests()
        )

        self.scoring_fixture.setUp()

        self.scoring_fixture.configuration = (
            self.configuration
        )

        data = (
            self.scoring_fixture.preliminary.model_dump()
        )

        data.update(
            workspace_id=self.workspace_id,
            source_candidate_id=(
                self.candidate.source_candidate_id
            ),
            title=self.candidate.title,
            start_seconds=self.candidate.start_seconds,
            end_seconds=self.candidate.end_seconds,
        )

        self.preliminary = (
            ScoringInput.model_validate(data)
        )

        data.update(
            scoring_stage="final",
            clip_asset_id=self.asset_id,
            quality_status=self.asset.quality_status,
        )

        self.final = (
            ScoringInput.model_validate(data)
        )

    def tearDown(self):

        self.db.rollback()
        self.db.close()
        self.engine.dispose()

    def count_scores(self):

        return self.db.execute(
            select(func.count()).select_from(
                ClipScore
            )
        ).scalar_one()

    def run_scoring(
        self,
        scoring_input,
        **options,
    ):

        return self.scoring_fixture.run_scoring(
            scoring_input,
            **options,
        )

    def persist(
        self,
        scoring_input=None,
        result=None,
        **overrides,
    ):

        if scoring_input is None:
            scoring_input = self.final

        if result is None:
            result = self.run_scoring(
                scoring_input
            )

        arguments = {
            "scoring_input": scoring_input,
            "result": result,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "processing_job_id": self.job_id,
            "attempt_number": (
                self.candidate.attempt_number
            ),
        }

        arguments.update(overrides)

        return persist_scoring_result(
            self.db,
            **arguments,
        )

    def change_input(
        self,
        scoring_input=None,
        **changes,
    ):

        if scoring_input is None:
            scoring_input = self.final

        data = scoring_input.model_dump()

        data.update(changes)

        return ScoringInput.model_validate(
            data
        )

    def test_preliminary_persistence(self):

        record = self.persist(
            self.preliminary
        )

        self.assertEqual(
            record.scoring_stage,
            "preliminary",
        )

        self.assertIsNone(
            record.clip_asset_id
        )

        self.assertEqual(
            record.eligibility_status,
            "pending",
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_final_persistence(self):

        record = self.persist()

        self.assertEqual(
            record.scoring_stage,
            "final",
        )

        self.assertEqual(
            record.clip_asset_id,
            self.asset_id,
        )

        self.assertEqual(
            record.eligibility_status,
            "eligible",
        )

        self.assertAlmostEqual(
            record.overall_score, 90
        )

        self.assertAlmostEqual(
            record.confidence_score, 85
        )

    def test_preliminary_and_final_coexist(self):

        preliminary = self.persist(
            self.preliminary
        )

        final = self.persist(
            self.final
        )

        self.assertNotEqual(
            preliminary.id,
            final.id,
        )

        self.assertEqual(
            self.count_scores(), 2
        )

    def test_missing_scores_preserved(self):

        result = self.run_scoring(
            self.final,
            missing=(
                "trending",
                "views",
                "audience_relevance",
                "uniqueness",
            ),
        )

        record = self.persist(
            result=result
        )

        self.assertIsNone(
            record.trending_score
        )

        self.assertIsNone(
            record.views_score
        )

        self.assertIsNone(
            record.audience_relevance_score
        )

        self.assertIsNone(
            record.uniqueness_score
        )

        self.assertIsNone(
            record.overall_score
        )

        self.assertIsNone(
            record.confidence_score
        )

        self.assertEqual(
            record.eligibility_status,
            "insufficient_evidence",
        )

        self.assertAlmostEqual(
            record.evidence["evidence_coverage"],
            60,
        )

    def test_policy_snapshot_preserved(self):

        record = self.persist()

        self.assertEqual(
            record.policy_snapshot,
            get_policy_snapshot(self.policy),
        )

    def test_execution_metadata_preserved(self):

        result = self.run_scoring(
            self.final
        )

        record = self.persist(
            result=result
        )

        self.assertEqual(
            record.evidence["execution_metadata"],
            result.to_dict()["metadata"],
        )

    def test_dimension_evidence_preserved(self):

        result = self.run_scoring(
            self.final
        )

        record = self.persist(
            result=result
        )

        for name, dimension in (
            result.assessment.dimensions.items()
        ):

            self.assertEqual(
                record.evidence["dimensions"][name],
                dimension.model_dump(mode="json"),
            )

    def test_identical_preliminary_retry(self):

        result = self.run_scoring(
            self.preliminary
        )

        first = self.persist(
            self.preliminary,
            result,
        )

        second = self.persist(
            self.preliminary,
            result,
        )

        self.assertEqual(
            first.id, second.id
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_identical_final_retry(self):

        result = self.run_scoring(
            self.final
        )

        first = self.persist(
            result=result
        )

        second = self.persist(
            result=result
        )

        self.assertEqual(
            first.id, second.id
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_identical_retry_after_commit(self):

        result = self.run_scoring(
            self.final
        )

        first_id = self.persist(
            result=result
        ).id

        self.db.commit()

        self.db.expunge_all()

        second = self.persist(
            result=result
        )

        self.assertEqual(
            first_id, second.id
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_conflicting_retry_rejected(self):

        first = self.persist()

        result = self.run_scoring(
            self.final,
            scores={"engagement": 95},
        )

        with self.assertRaises(
            ScoringPersistenceConflictError
        ):

            self.persist(result=result)

        self.assertEqual(
            first.engagement_score, 90
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_wrong_workspace_rejected(self):

        scoring_input = self.change_input(
            workspace_id=str(uuid4())
        )

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(scoring_input)

        self.assertEqual(
            self.count_scores(), 0
        )

    def test_unknown_candidate_rejected(self):

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(
                candidate_id=str(uuid4())
            )

    def test_unknown_job_rejected(self):

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(
                processing_job_id=str(uuid4())
            )

    def test_unknown_policy_rejected(self):

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(
                policy_id=str(uuid4())
            )

    def test_wrong_attempt_rejected(self):

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(
                attempt_number=(
                    self.candidate.attempt_number + 1
                )
            )

    def test_boolean_attempt_rejected(self):

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(
                attempt_number=True
            )

    def test_wrong_source_candidate_rejected(self):

        scoring_input = self.change_input(
            source_candidate_id="wrong-candidate"
        )

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(scoring_input)

    def test_unknown_asset_rejected(self):

        scoring_input = self.change_input(
            clip_asset_id=str(uuid4())
        )

        with self.assertRaises(
            ScoringOwnershipError
        ):

            self.persist(scoring_input)

    def test_candidate_timestamp_mismatch(self):

        scoring_input = self.change_input(
            end_seconds=(
                self.final.end_seconds + 1
            )
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(scoring_input)

    def test_rendered_duration_mismatch(self):

        self.asset.duration_seconds += 2

        self.db.flush()

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist()

    def test_quality_status_mismatch(self):

        scoring_input = self.change_input(
            quality_status="failed"
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(scoring_input)

    def test_configuration_mismatch(self):

        result = self.run_scoring(
            self.final
        )

        configuration = replace(
            result.configuration,
            minimum_overall_score=95,
        )

        modified = replace(
            result,
            configuration=configuration,
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(result=modified)

    def test_execution_identity_mismatch(self):

        result = self.run_scoring(
            self.final
        )

        modified = replace(
            result,
            workspace_id=str(uuid4()),
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(result=modified)

    def test_modified_evidence_rejected(self):

        result = self.run_scoring(
            self.final
        )

        evidence = (
            result.assessment
            .dimensions["engagement"]
            .evidence[0]
        )

        evidence.description = (
            "Manipulated evidence."
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(result=result)

    def test_modified_aggregate_rejected(self):

        result = self.run_scoring(
            self.final
        )

        weighted = (
            result.weighted_scores.model_copy(
                update={"overall_score": 100}
            )
        )

        modified = replace(
            result,
            weighted_scores=weighted,
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(result=modified)

    def test_modified_eligibility_rejected(self):

        result = self.run_scoring(
            self.final
        )

        evaluation = (
            result.evaluation.model_copy(
                update={
                    "overall_score": 100,
                }
            )
        )

        modified = replace(
            result,
            evaluation=evaluation,
        )

        with self.assertRaises(
            ScoringConsistencyError
        ):

            self.persist(result=modified)

    def test_failed_quality_blocker_preserved(self):

        self.asset.quality_status = "failed"

        self.asset.review_status = "not_ready"

        self.db.flush()

        scoring_input = self.change_input(
            quality_status="failed"
        )

        record = self.persist(
            scoring_input
        )

        self.assertEqual(
            record.eligibility_status,
            "blocked",
        )

        self.assertIn(
            "quality_control_failed",
            record.blockers,
        )

    def test_low_confidence_blocker_preserved(self):

        result = self.run_scoring(
            self.final,
            confidence=60,
        )

        record = self.persist(
            result=result
        )

        self.assertEqual(
            record.eligibility_status,
            "blocked",
        )

        self.assertIn(
            "confidence_below_threshold",
            record.blockers,
        )

    def test_caller_rollback_removes_score(self):

        self.persist()

        self.assertEqual(
            self.count_scores(), 1
        )

        self.db.rollback()

        self.assertEqual(
            self.count_scores(), 0
        )

    def test_caller_commit_preserves_score(self):

        score_id = self.persist().id

        self.db.commit()

        self.db.expunge_all()

        self.assertIsNotNone(
            self.db.get(ClipScore, score_id)
        )

        self.assertEqual(
            self.count_scores(), 1
        )

    def assert_database_duplicate_rejected(
        self,
        scoring_input,
    ):

        record = self.persist(
            scoring_input
        )

        values = {
            column.name: copy.deepcopy(
                getattr(record, column.name)
            )
            for column in ClipScore.__table__.columns
            if column.name not in (
                "id",
                "created_at",
            )
        }

        self.db.commit()

        self.db.add(
            ClipScore(**values)
        )

        with self.assertRaises(
            IntegrityError
        ):

            self.db.flush()

        self.db.rollback()

        self.assertEqual(
            self.count_scores(), 1
        )

    def test_database_preliminary_uniqueness(self):

        self.assert_database_duplicate_rejected(
            self.preliminary
        )

    def test_database_final_uniqueness(self):

        self.assert_database_duplicate_rejected(
            self.final
        )

    def test_historical_policy_preserved(self):

        first = self.persist()

        old_snapshot = copy.deepcopy(
            first.policy_snapshot
        )

        self.policy.is_active = False

        self.db.flush()

        new_policy = ScoringPolicy(
            workspace_id=self.workspace_id,
            name="Synthetic policy version 2",
            version=self.policy.version + 1,
            is_active=True,
            **self.configuration.to_dict(),
        )

        self.db.add(new_policy)

        self.db.flush()

        second = self.persist(
            policy_id=new_policy.id
        )

        self.assertNotEqual(
            first.id, second.id
        )

        self.assertEqual(
            first.policy_snapshot,
            old_snapshot,
        )

        self.assertEqual(
            self.count_scores(), 2
        )

    def test_review_status_not_modified(self):

        previous_status = (
            self.asset.review_status
        )

        self.persist()

        self.assertEqual(
            self.asset.review_status,
            previous_status,
        )


if __name__ == "__main__":

    unittest.main()
