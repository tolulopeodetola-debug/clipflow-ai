import json
import unittest

from uuid import uuid4

from sqlalchemy import select

from isolated_data import scoring_session

from app.models import (
    ClipAsset,
    ClipScore,
    ScoringPolicy,
)

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
)

from app.services.scoring_read_service import (
    get_clip_scoring,
    serialize_score_summary,
    ScoringReadError,
    ScoringReadNotFoundError,
    ScoringReadConsistencyError,
)

from app.services.scoring_policy_service import (
    get_policy_snapshot,
)


class ScoringReadServiceTests(unittest.TestCase):

    def setUp(self):

        self.db = scoring_session(self)

        self.final_score = self.db.scalars(
            select(ClipScore).where(
                ClipScore.scoring_stage == "final"
            )
        ).first()

        self.assertIsNotNone(
            self.final_score,
            "Synthetic scoring fixture is missing.",
        )

        self.asset = self.db.get(
            ClipAsset,
            self.final_score.clip_asset_id,
        )

        self.policy = self.db.get(
            ScoringPolicy,
            self.final_score.policy_id,
        )

        self.workspace_id = self.policy.workspace_id

        self.preliminary_score = self.db.scalars(
            select(ClipScore).where(
                ClipScore.candidate_id
                == self.asset.candidate_id,
                ClipScore.policy_id
                == self.policy.id,
                ClipScore.scoring_stage
                == "preliminary",
            )
        ).one()

    def read_scoring(self, asset_id=None):

        return get_clip_scoring(
            self.db,
            clip_asset_id=asset_id or self.asset.id,
            workspace_id=self.workspace_id,
        )

    def read_final(self):

        return self.read_scoring()["final"]

    def test_schema_version(self):

        self.assertEqual(
            self.read_scoring()["schema_version"],
            "1.0",
        )

    def test_final_available(self):

        self.assertEqual(
            self.read_scoring()["scoring_status"],
            "final_available",
        )

    def test_preliminary_available(self):

        self.assertIsNotNone(
            self.read_scoring()["preliminary"]
        )

    def test_asset_identity(self):

        result = self.read_scoring()

        self.assertEqual(
            result["clip_asset_id"],
            self.asset.id,
        )

        self.assertEqual(
            result["final"]["clip_asset_id"],
            self.asset.id,
        )

    def test_candidate_identity(self):

        result = self.read_scoring()

        self.assertEqual(
            result["candidate_id"],
            self.asset.candidate_id,
        )

        self.assertEqual(
            result["preliminary"]["candidate_id"],
            self.asset.candidate_id,
        )

        self.assertEqual(
            result["final"]["candidate_id"],
            self.asset.candidate_id,
        )

    def test_preliminary_asset_is_null(self):

        self.assertIsNone(
            self.read_scoring()["preliminary"][
                "clip_asset_id"
            ]
        )

    def test_scoring_stages(self):

        result = self.read_scoring()

        self.assertEqual(
            result["preliminary"]["scoring_stage"],
            "preliminary",
        )

        self.assertEqual(
            result["final"]["scoring_stage"],
            "final",
        )

    def test_score_identity(self):

        result = self.read_scoring()

        self.assertEqual(
            result["preliminary"]["score_id"],
            self.preliminary_score.id,
        )

        self.assertEqual(
            result["final"]["score_id"],
            self.final_score.id,
        )

    def test_all_eight_dimensions(self):

        self.assertEqual(
            set(self.read_final()["dimensions"]),
            set(SCORING_DIMENSIONS),
        )

    def test_dimension_values_match_database(self):

        dimensions = self.read_final()["dimensions"]

        for name in SCORING_DIMENSIONS:

            with self.subTest(dimension=name):

                self.assertEqual(
                    dimensions[name]["score"],
                    getattr(
                        self.final_score,
                        f"{name}_score",
                    ),
                )

    def test_missing_scores_remain_null(self):

        final = self.read_final()

        for name in final["missing_dimensions"]:

            with self.subTest(dimension=name):

                self.assertIsNone(
                    final["dimensions"][name]["score"]
                )

                self.assertEqual(
                    final["dimensions"][name]["status"],
                    "missing_evidence",
                )

    def test_missing_and_available_dimensions(self):

        final = self.read_final()

        available = set(
            final["available_dimensions"]
        )

        missing = set(
            final["missing_dimensions"]
        )

        self.assertFalse(
            available.intersection(missing)
        )

        self.assertEqual(
            available.union(missing),
            set(SCORING_DIMENSIONS),
        )

    def test_overall_score_preserved(self):

        self.assertEqual(
            self.read_final()["overall_score"],
            self.final_score.overall_score,
        )

    def test_confidence_score_preserved(self):

        self.assertEqual(
            self.read_final()["confidence_score"],
            self.final_score.confidence_score,
        )

    def test_eligibility_preserved(self):

        self.assertEqual(
            self.read_final()["eligibility_status"],
            self.final_score.eligibility_status,
        )

    def test_blockers_preserved(self):

        self.assertEqual(
            self.read_final()["blockers"],
            self.final_score.blockers,
        )

    def test_evidence_coverage_preserved(self):

        self.assertEqual(
            self.read_final()["evidence_coverage"],
            self.final_score.evidence[
                "evidence_coverage"
            ],
        )

    def test_policy_identity(self):

        policy = self.read_final()["policy"]

        self.assertEqual(
            policy["policy_id"],
            self.final_score.policy_id,
        )

        self.assertEqual(
            policy["version"],
            self.final_score.policy_snapshot["version"],
        )

    def test_flat_policy_snapshot_compatibility(self):

        snapshot = self.final_score.policy_snapshot

        self.assertEqual(
            snapshot,
            get_policy_snapshot(self.policy),
        )

        self.assertIn("weights", snapshot)
        self.assertIn("thresholds", snapshot)

        self.assertNotIn(
            "configuration",
            snapshot,
        )

        final = self.read_final()

        self.assertEqual(
            final["policy"]["minimum_overall_score"],
            snapshot["minimum_overall_score"],
        )

        self.assertEqual(
            final["policy"]["minimum_confidence"],
            snapshot["minimum_confidence"],
        )

    def test_historical_weights_preserved(self):

        dimensions = self.read_final()["dimensions"]

        snapshot = self.final_score.policy_snapshot

        for name in SCORING_DIMENSIONS:

            self.assertEqual(
                dimensions[name]["weight"],
                snapshot["weights"][name],
            )

    def test_historical_thresholds_preserved(self):

        dimensions = self.read_final()["dimensions"]

        snapshot = self.final_score.policy_snapshot

        for name in SCORING_DIMENSIONS:

            self.assertEqual(
                dimensions[name]["threshold"],
                snapshot["thresholds"][name],
            )

    def test_below_threshold_status(self):

        dimensions = self.read_final()["dimensions"]

        for name, dimension in dimensions.items():

            score = dimension["score"]

            if (
                score is not None
                and score < dimension["threshold"] - 1e-8
            ):

                self.assertEqual(
                    dimension["status"],
                    "below_threshold",
                )

    def test_model_metadata_preserved(self):

        final = self.read_final()

        self.assertEqual(
            final["model_name"],
            self.final_score.model_name,
        )

        self.assertEqual(
            final["scoring_engine_version"],
            self.final_score.scoring_engine_version,
        )

    def test_quality_status_preserved(self):

        self.assertEqual(
            self.read_scoring()["quality_status"],
            self.asset.quality_status,
        )

    def test_review_status_preserved(self):

        self.assertEqual(
            self.read_scoring()["review_status"],
            self.asset.review_status,
        )

    def test_unknown_clip_rejected(self):

        with self.assertRaises(
            ScoringReadNotFoundError
        ):

            self.read_scoring(str(uuid4()))

    def test_incorrect_workspace_rejected(self):

        with self.assertRaises(
            ScoringReadNotFoundError
        ):

            get_clip_scoring(
                self.db,
                clip_asset_id=self.asset.id,
                workspace_id=str(uuid4()),
            )

    def test_invalid_clip_identifier(self):

        with self.assertRaises(ScoringReadError):

            self.read_scoring("invalid")

    def test_invalid_workspace_identifier(self):

        with self.assertRaises(ScoringReadError):

            get_clip_scoring(
                self.db,
                clip_asset_id=self.asset.id,
                workspace_id="invalid",
            )

    def test_legacy_clip_compatibility(self):

        assets = self.db.scalars(
            select(ClipAsset)
        ).all()

        legacy_count = 0

        for asset in assets:

            score = self.db.scalars(
                select(ClipScore).where(
                    ClipScore.candidate_id
                    == asset.candidate_id
                )
            ).first()

            if score is not None:
                continue

            result = self.read_scoring(asset.id)

            self.assertEqual(
                result["scoring_status"],
                "not_scored",
            )

            self.assertIsNone(
                result["preliminary"]
            )

            self.assertIsNone(
                result["final"]
            )

            self.assertEqual(
                result["review_status"],
                asset.review_status,
            )

            legacy_count += 1

        self.assertGreater(legacy_count, 0)

    def test_sensitive_fields_excluded(self):

        serialized = json.dumps(
            self.read_scoring(),
            allow_nan=False,
        )

        forbidden = (
            "response_id",
            "transcript",
            "clip_path",
            "caption_path",
            "audio_path",
            "execution_metadata",
            "reasoning",
            "policy_snapshot",
        )

        for field in forbidden:

            with self.subTest(field=field):

                self.assertNotIn(
                    f'"{field}"',
                    serialized,
                )

    def test_response_json_serializable(self):

        result = self.read_scoring()

        self.assertEqual(
            json.loads(
                json.dumps(
                    result,
                    allow_nan=False,
                )
            ),
            result,
        )

    def test_repeat_reads_are_consistent(self):

        self.assertEqual(
            self.read_scoring(),
            self.read_scoring(),
        )

    def test_read_does_not_modify_database(self):

        self.read_scoring()

        self.assertFalse(self.db.new)
        self.assertFalse(self.db.dirty)
        self.assertFalse(self.db.deleted)


if __name__ == "__main__":

    unittest.main()
