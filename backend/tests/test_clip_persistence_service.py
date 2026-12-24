import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from sqlalchemy import (
    create_engine,
    event,
    select,
    func,
)

from sqlalchemy.orm import sessionmaker

from fastapi import HTTPException

from app.db.base import Base

from app.models import (
    Workspace,
    Video,
    ProcessingJob,
    Candidate,
    ClipAsset,
    ReviewDecision,
)

from app.services import (
    clip_persistence_service as persistence,
)

from app.services import (
    job_completion_service as completion,
)


class ClipPersistenceTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()

        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.results_dir = (
            self.root
            / "storage"
            / "processing_results"
        )

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, record):
            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        Base.metadata.create_all(self.engine)

        self.Session = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        patches = [
            patch.object(
                persistence,
                "BACKEND_DIR",
                self.root,
            ),
            patch.object(
                persistence,
                "RESULTS_DIR",
                self.results_dir,
            ),
            patch.object(
                completion,
                "SessionLocal",
                self.Session,
            ),
        ]

        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        with self.Session() as db:

            workspace = Workspace(
                name="Test Workspace",
                slug="test-workspace",
            )

            db.add(workspace)
            db.flush()

            video = Video(
                workspace_id=workspace.id,
                original_filename="test.mp4",
                stored_filename="test.mp4",
                file_size_bytes=1000,
            )

            db.add(video)
            db.flush()

            job = ProcessingJob(
                video_id=video.id,
                status="running",
                current_stage="finalizing",
                progress=99,
                attempt_count=1,
            )

            db.add(job)
            db.commit()

            self.job_id = job.id
            self.video_id = video.id

        self.source_id = (
            f"{self.video_id}_1"
        )

        self.attempt_dir = (
            self.results_dir
            / self.job_id
            / "attempt_1"
        )

        assets_dir = (
            self.attempt_dir / "assets"
        )

        assets_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.clip_path = (
            assets_dir
            / f"{self.source_id}.mp4"
        )

        self.caption_path = (
            assets_dir
            / f"{self.source_id}.ass"
        )

        self.clip_path.write_bytes(
            b"test-video-data"
        )

        self.caption_path.write_text(
            "test captions",
            encoding="utf-8",
        )

        self.candidate = {
            "candidate_id": self.source_id,
            "start": 10.0,
            "end": 55.0,
            "duration_seconds": 45.0,
            "duration_profile": "45-60 seconds",
            "title": "Test candidate",
            "hook": "Test hook",
            "summary": "Test description",
            "reason": "Test engagement reason",
            "engagement_score": 95,
        }

        self.result = {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "attempt": 1,
            "status": "completed",
            "moment_detection": {
                "candidates": [
                    self.candidate,
                ],
            },
            "clips": [
                {
                    "candidate_id": self.source_id,
                    "candidate": self.candidate,
                    "status": "passed",
                    "review_status": "pending_review",
                    "assets": {
                        "clip_path": str(
                            self.clip_path
                        ),
                        "caption_path": str(
                            self.caption_path
                        ),
                        "file_size_bytes": (
                            self.clip_path
                            .stat()
                            .st_size
                        ),
                    },
                    "quality_control": {
                        "status": "passed",
                        "video_path": str(
                            self.clip_path
                        ),
                        "media": {
                            "duration_seconds": 45.0,
                        },
                        "checks": [],
                    },
                },
            ],
        }

        self.save_result()

    def save_result(self):

        path = (
            self.attempt_dir / "result.json"
        )

        path.write_text(
            json.dumps(self.result),
            encoding="utf-8",
        )

    def counts(self):

        with self.Session() as db:

            return (
                db.scalar(
                    select(func.count())
                    .select_from(Candidate)
                ),
                db.scalar(
                    select(func.count())
                    .select_from(ClipAsset)
                ),
            )

    def import_result(self):

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            summary = (
                persistence.persist_processing_result(
                    db,
                    job,
                    self.result,
                )
            )

            db.commit()

            return summary

    def test_successful_import(self):

        summary = self.import_result()

        self.assertEqual(
            summary["candidates_created"],
            1,
        )

        self.assertEqual(
            summary["clips_created"],
            1,
        )

        self.assertEqual(
            self.counts(),
            (1, 1),
        )

    def test_duplicate_import(self):

        self.import_result()

        summary = self.import_result()

        self.assertEqual(
            summary["candidates_existing"],
            1,
        )

        self.assertEqual(
            summary["clips_existing"],
            1,
        )

        self.assertEqual(
            self.counts(),
            (1, 1),
        )

    def test_existing_approval_is_preserved(self):

        self.import_result()

        with self.Session() as db:

            clip = db.scalar(
                select(ClipAsset)
            )

            clip.review_status = "approved"
            clip.title = "Human edited title"
            clip.hashtags = ["#test"]

            db.add(
                ReviewDecision(
                    clip_asset_id=clip.id,
                    decision="approved",
                    previous_status="pending_review",
                    reviewer_type="human",
                )
            )

            db.commit()

        self.import_result()

        with self.Session() as db:

            clip = db.scalar(
                select(ClipAsset)
            )

            self.assertEqual(
                clip.review_status,
                "approved",
            )

            self.assertEqual(
                clip.title,
                "Human edited title",
            )

            self.assertEqual(
                clip.hashtags,
                ["#test"],
            )

            self.assertEqual(
                db.scalar(
                    select(func.count())
                    .select_from(ReviewDecision)
                ),
                1,
            )

    def test_relative_asset_paths(self):

        self.import_result()

        with self.Session() as db:

            clip = db.scalar(
                select(ClipAsset)
            )

            self.assertFalse(
                Path(clip.clip_path).is_absolute()
            )

            self.assertTrue(
                (self.root / clip.clip_path)
                .is_file()
            )

            self.assertNotIn(
                "video_path",
                clip.quality_report,
            )

    def test_unrendered_candidate_is_retained(self):

        second = dict(self.candidate)

        second["candidate_id"] = (
            f"{self.video_id}_2"
        )

        self.result[
            "moment_detection"
        ]["candidates"].append(second)

        self.import_result()

        self.assertEqual(
            self.counts(),
            (2, 1),
        )

    def test_failed_render_without_assets(self):

        clip = self.result["clips"][0]

        clip["status"] = "failed"
        clip["review_status"] = "not_ready"
        clip["assets"] = None

        summary = self.import_result()

        self.assertEqual(
            summary["clips_without_assets"],
            1,
        )

        self.assertEqual(
            self.counts(),
            (1, 0),
        )

    def test_failed_qc_asset_is_not_ready(self):

        clip = self.result["clips"][0]

        clip["status"] = "failed"

        clip["quality_control"][
            "status"
        ] = "failed"

        self.import_result()

        with self.Session() as db:

            asset = db.scalar(
                select(ClipAsset)
            )

            self.assertEqual(
                asset.review_status,
                "not_ready",
            )

    def test_missing_asset_rolls_back(self):

        self.clip_path.unlink()

        with self.assertRaises(
            FileNotFoundError
        ):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_wrong_attempt_is_rejected(self):

        self.result["attempt"] = 2

        with self.assertRaises(ValueError):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_duplicate_candidate_is_rejected(self):

        self.result[
            "moment_detection"
        ]["candidates"].append(
            self.candidate
        )

        with self.assertRaises(ValueError):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_unknown_clip_candidate_is_rejected(self):

        self.result["clips"][0][
            "candidate_id"
        ] = f"{self.video_id}_999"

        with self.assertRaises(ValueError):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_file_size_mismatch_is_rejected(self):

        self.result["clips"][0]["assets"][
            "file_size_bytes"
        ] = 999999

        with self.assertRaises(ValueError):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_unexpected_asset_path_is_rejected(self):

        other = self.root / "unexpected.mp4"

        other.write_bytes(b"unexpected")

        self.result["clips"][0]["assets"][
            "clip_path"
        ] = str(other)

        with self.assertRaises(ValueError):
            self.import_result()

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_automatic_job_completion(self):

        response = (
            completion.complete_job_with_assets(
                self.job_id
            )
        )

        self.assertEqual(
            response["status"],
            "completed",
        )

        self.assertEqual(
            response["progress"],
            100,
        )

        self.assertEqual(
            self.counts(),
            (1, 1),
        )

        with self.Session() as db:

            job = db.get(
                ProcessingJob,
                self.job_id,
            )

            self.assertEqual(
                job.status,
                "completed",
            )

    def test_completion_failure_is_atomic(self):

        self.caption_path.unlink()

        with self.assertRaises(
            FileNotFoundError
        ):

            completion.complete_job_with_assets(
                self.job_id
            )

        self.assertEqual(
            self.counts(),
            (0, 0),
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

    def test_empty_result_completes_job(self):

        self.result[
            "moment_detection"
        ]["candidates"] = []

        self.result["clips"] = []

        self.save_result()

        response = (
            completion.complete_job_with_assets(
                self.job_id
            )
        )

        self.assertEqual(
            response["status"],
            "completed",
        )

        self.assertEqual(
            self.counts(),
            (0, 0),
        )

    def test_completed_job_cannot_complete_twice(self):

        completion.complete_job_with_assets(
            self.job_id
        )

        with self.assertRaises(
            HTTPException
        ) as context:

            completion.complete_job_with_assets(
                self.job_id
            )

        self.assertEqual(
            context.exception.status_code,
            409,
        )

        self.assertEqual(
            self.counts(),
            (1, 1),
        )

    def test_commit_failure_rolls_back(self):

        with patch(
            "sqlalchemy.orm.Session.commit",
            side_effect=RuntimeError(
                "Simulated commit failure"
            ),
        ):

            with self.assertRaises(RuntimeError):

                completion.complete_job_with_assets(
                    self.job_id
                )

        self.assertEqual(
            self.counts(),
            (0, 0),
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


if __name__ == "__main__":
    unittest.main()
