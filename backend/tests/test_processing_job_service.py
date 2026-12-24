import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models import Workspace, Video
from app.services import processing_job_service as service


class ProcessingJobServiceTests(unittest.TestCase):

    def setUp(self):

        self.temp_dir = tempfile.TemporaryDirectory()

        self.engine = create_engine(
            f"sqlite:///{Path(self.temp_dir.name) / 'test.db'}"
        )

        Base.metadata.create_all(self.engine)

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        self.session_patch = patch.object(
            service,
            "SessionLocal",
            self.SessionLocal,
        )

        self.session_patch.start()

        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session_patch.stop)

        with self.SessionLocal() as db:

            workspace = Workspace(
                name="Test Workspace",
                slug="test",
            )

            db.add(workspace)
            db.flush()

            self.video_ids = []

            for index in range(2):

                video = Video(
                    workspace_id=workspace.id,
                    original_filename=f"video_{index}.mp4",
                    stored_filename=f"video_{index}.mp4",
                    file_size_bytes=1000,
                    status="uploaded",
                )

                db.add(video)
                db.flush()

                self.video_ids.append(video.id)

            db.commit()

        self.video_id = self.video_ids[0]

    def assert_http_error(self, status, function, *args, **kwargs):

        with self.assertRaises(HTTPException) as context:
            function(*args, **kwargs)

        self.assertEqual(
            context.exception.status_code,
            status,
        )

    def create_running_job(self):

        job = service.create_job(self.video_id)

        claimed = service.claim_next_job()

        self.assertEqual(
            claimed["job_id"],
            job["job_id"],
        )

        return claimed

    def test_create_job(self):

        job = service.create_job(self.video_id)

        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["progress"], 0)
        self.assertEqual(job["max_clips"], 5)
        self.assertEqual(job["attempt_count"], 0)

    def test_custom_job_configuration(self):

        job = service.create_job(
            self.video_id,
            max_clips=3,
            language="en",
        )

        self.assertEqual(job["max_clips"], 3)
        self.assertEqual(job["language"], "en")

    def test_duplicate_active_job_is_rejected(self):

        service.create_job(self.video_id)

        self.assert_http_error(
            409,
            service.create_job,
            self.video_id,
        )

    def test_missing_video_is_rejected(self):

        self.assert_http_error(
            404,
            service.create_job,
            "00000000-0000-0000-0000-000000000000",
        )

    def test_invalid_clip_count_is_rejected(self):

        self.assert_http_error(
            400,
            service.create_job,
            self.video_id,
            max_clips=11,
        )

    def test_get_job(self):

        job = service.create_job(self.video_id)

        saved = service.get_job(job["job_id"])

        self.assertEqual(saved, job)

    def test_list_jobs(self):

        service.create_job(self.video_ids[0])
        service.create_job(self.video_ids[1])

        self.assertEqual(len(service.list_jobs()), 2)

        self.assertEqual(
            len(service.list_jobs(self.video_id)),
            1,
        )

    def test_claim_next_job(self):

        job = self.create_running_job()

        self.assertEqual(job["status"], "running")
        self.assertEqual(job["attempt_count"], 1)
        self.assertIsNotNone(job["started_at"])

    def test_empty_queue_returns_none(self):

        self.assertIsNone(service.claim_next_job())

    def test_jobs_are_claimed_in_fifo_order(self):

        first = service.create_job(self.video_ids[0])

        service.create_job(self.video_ids[1])

        claimed = service.claim_next_job()

        self.assertEqual(
            claimed["job_id"],
            first["job_id"],
        )

    def test_only_one_job_runs_at_a_time(self):

        self.create_running_job()

        service.create_job(self.video_ids[1])

        self.assertIsNone(service.claim_next_job())

    def test_update_progress(self):

        job = self.create_running_job()

        updated = service.update_job_progress(
            job["job_id"],
            "transcription",
            30,
        )

        self.assertEqual(updated["progress"], 30)

        self.assertEqual(
            updated["current_stage"],
            "transcription",
        )

    def test_progress_cannot_move_backwards(self):

        job = self.create_running_job()

        service.update_job_progress(
            job["job_id"],
            "transcription",
            30,
        )

        self.assert_http_error(
            409,
            service.update_job_progress,
            job["job_id"],
            "audio_extraction",
            10,
        )

    def test_complete_job(self):

        job = self.create_running_job()

        completed = service.complete_job(job["job_id"])

        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["progress"], 100)
        self.assertIsNotNone(completed["finished_at"])

    def test_queued_job_cannot_be_completed(self):

        job = service.create_job(self.video_id)

        self.assert_http_error(
            409,
            service.complete_job,
            job["job_id"],
        )

    def test_fail_job(self):

        job = self.create_running_job()

        failed = service.fail_job(
            job["job_id"],
            "Simulated transcription failure",
        )

        self.assertEqual(failed["status"], "failed")

        self.assertEqual(
            failed["error_message"],
            "Simulated transcription failure",
        )

    def test_retry_failed_job(self):

        job = self.create_running_job()

        service.fail_job(
            job["job_id"],
            "Simulated failure",
        )

        retried = service.retry_job(job["job_id"])

        self.assertEqual(retried["status"], "queued")
        self.assertEqual(retried["progress"], 0)
        self.assertEqual(retried["attempt_count"], 1)
        self.assertIsNone(retried["error_message"])

        claimed = service.claim_next_job()

        self.assertEqual(claimed["attempt_count"], 2)

    def test_completed_job_cannot_be_retried(self):

        job = self.create_running_job()

        service.complete_job(job["job_id"])

        self.assert_http_error(
            409,
            service.retry_job,
            job["job_id"],
        )

    def test_recover_interrupted_jobs(self):

        job = self.create_running_job()

        count = service.recover_interrupted_jobs()

        self.assertEqual(count, 1)

        recovered = service.get_job(job["job_id"])

        self.assertEqual(
            recovered["status"],
            "interrupted",
        )

        retried = service.retry_job(job["job_id"])

        self.assertEqual(retried["status"], "queued")


if __name__ == "__main__":
    unittest.main()
