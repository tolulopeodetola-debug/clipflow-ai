import tempfile
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.db.session import get_db
from app.db.base import Base
from app.models import ProcessingJob, Workspace, Video
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.api import jobs as api


class JobsAPITests(unittest.TestCase):

    def setUp(self):

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.video_id = str(uuid.uuid4())
        self.job_id = str(uuid.uuid4())
        self.candidate_id = f"{self.video_id}_1"

        self.job = {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "status": "queued",
            "attempt_count": 1,
            "progress": 0,
        }

        self.job_url = f"/api/v1/jobs/{self.job_id}"

        self.submit_url = (
            f"/api/v1/videos/{self.video_id}/process"
        )

        self.clip_url = (
            f"{self.job_url}/clips/{self.candidate_id}"
        )

        # Verify the real ownership dependency before the mocked pipeline.
        engine = create_engine(f"sqlite:///{self.root / 'jobs.db'}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        factory = sessionmaker(engine)
        with factory.begin() as db:
            workspace = Workspace(name="Default", slug="default")
            db.add(workspace)
            db.flush()
            db.add(Video(id=self.video_id, workspace_id=workspace.id, original_filename="a.mp4",
                         stored_filename="a.mp4", file_size_bytes=1, status="uploaded"))
            db.flush()
            db.add(ProcessingJob(id=self.job_id, video_id=self.video_id, status="queued"))

        def session():
            with factory() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: session}))
        self.mocks = {}

        for name in [
            "create_job",
            "get_job",
            "list_jobs",
            "retry_job",
            "get_pipeline_result",
            "get_attempt_directory",
        ]:

            patcher = patch.object(api, name)

            self.mocks[name] = patcher.start()

            self.addCleanup(patcher.stop)

        self.mocks["create_job"].return_value = self.job
        self.mocks["get_job"].return_value = self.job
        self.mocks["list_jobs"].return_value = [self.job]
        self.mocks["retry_job"].return_value = self.job

        self.mocks[
            "get_attempt_directory"
        ].return_value = self.root

        self.assets = self.root / "assets"
        self.assets.mkdir()

        self.clip_path = (
            self.assets / f"{self.candidate_id}.mp4"
        )

        self.clip_path.write_bytes(b"test-clip")

        self.result = {
            "job_id": self.job_id,
            "video_id": self.video_id,
            "attempt": 1,
            "status": "completed",
            "summary": {
                "reviewable_clips": 1,
            },
            "message": "Processing completed.",
            "clips": [
                {
                    "candidate_id": self.candidate_id,
                    "candidate": {
                        "title": "Test clip",
                        "engagement_score": 95,
                    },
                    "status": "passed",
                    "review_status": "pending_review",
                    "quality_control": {
                        "status": "passed",
                    },
                    "assets": {
                        "clip_path": str(self.clip_path),
                    },
                    "error_message": None,
                }
            ],
        }

        self.mocks[
            "get_pipeline_result"
        ].return_value = self.result

    def complete_job(self):

        self.job["status"] = "completed"
        self.job["progress"] = 100

    def test_submit_processing_job(self):

        response = self.client.post(
            self.submit_url,
            json={},
        )

        self.assertEqual(response.status_code, 202)

        self.mocks["create_job"].assert_called_once_with(
            video_id=self.video_id,
            max_clips=5,
            language=None,
        )

    def test_custom_processing_configuration(self):

        response = self.client.post(
            self.submit_url,
            json={
                "max_clips": 3,
                "language": "en",
            },
        )

        self.assertEqual(response.status_code, 202)

        self.mocks["create_job"].assert_called_once_with(
            video_id=self.video_id,
            max_clips=3,
            language="en",
        )

    def test_invalid_clip_count(self):

        response = self.client.post(
            self.submit_url,
            json={"max_clips": 11},
        )

        self.assertEqual(response.status_code, 422)

        self.mocks["create_job"].assert_not_called()

    def test_duplicate_job_rejected(self):

        self.mocks["create_job"].side_effect = (
            HTTPException(
                status_code=409,
                detail="Active job already exists.",
            )
        )

        response = self.client.post(
            self.submit_url,
            json={},
        )

        self.assertEqual(response.status_code, 409)

    def test_list_jobs(self):

        response = self.client.get("/api/v1/jobs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)

    def test_filter_jobs_by_video(self):

        response = self.client.get(
            "/api/v1/jobs",
            params={"video_id": self.video_id},
        )

        self.assertEqual(response.status_code, 200)

        self.mocks["list_jobs"].assert_called_once_with(
            video_id=self.video_id
        )

    def test_get_job(self):

        response = self.client.get(self.job_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["status"],
            "queued",
        )

    def test_missing_job(self):

        self.mocks["get_job"].side_effect = (
            HTTPException(
                status_code=404,
                detail="Job not found.",
            )
        )

        response = self.client.get(self.job_url)

        self.assertEqual(response.status_code, 404)

    def test_retry_job(self):

        response = self.client.post(
            f"{self.job_url}/retry"
        )

        self.assertEqual(response.status_code, 202)

        self.mocks["retry_job"].assert_called_once_with(
            self.job_id
        )

    def test_completed_result(self):

        self.complete_job()

        response = self.client.get(
            f"{self.job_url}/result"
        )

        self.assertEqual(response.status_code, 200)

        clip = response.json()["clips"][0]

        self.assertEqual(
            clip["preview_url"],
            self.clip_url,
        )

        self.assertNotIn("assets", clip)

    def test_running_job_result_is_blocked(self):

        self.job["status"] = "running"

        response = self.client.get(
            f"{self.job_url}/result"
        )

        self.assertEqual(response.status_code, 409)

    def test_inconsistent_attempt_is_blocked(self):

        self.complete_job()

        self.result["attempt"] = 2

        response = self.client.get(
            f"{self.job_url}/result"
        )

        self.assertEqual(response.status_code, 409)

    def test_preview_clip(self):

        self.complete_job()

        response = self.client.get(self.clip_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"test-clip")

        self.assertEqual(
            response.headers["content-type"],
            "video/mp4",
        )

    def test_failed_clip_cannot_be_previewed(self):

        self.complete_job()

        self.result["clips"][0]["status"] = "failed"

        response = self.client.get(self.clip_url)

        self.assertEqual(response.status_code, 409)

    def test_missing_clip_asset(self):

        self.complete_job()

        self.clip_path.unlink()

        response = self.client.get(self.clip_url)

        self.assertEqual(response.status_code, 404)

    def test_unknown_candidate_is_rejected(self):

        self.complete_job()

        response = self.client.get(
            f"{self.job_url}/clips/{self.video_id}_99"
        )

        self.assertEqual(response.status_code, 404)

    def test_warning_clip_is_reviewable(self):

        self.complete_job()

        self.result["clips"][0]["status"] = (
            "passed_with_warnings"
        )

        response = self.client.get(self.clip_url)

        self.assertEqual(response.status_code, 200)

    def test_manual_processing_is_blocked(self):

        prefix = f"/api/v1/videos/{self.video_id}"

        endpoints = [
            "extract-audio",
            "transcribe",
            "detect-moments",
            f"candidates/{self.candidate_id}/render",
            f"candidates/{self.candidate_id}/quality-check",
        ]

        for endpoint in endpoints:

            with self.subTest(endpoint=endpoint):

                response = self.client.post(
                    f"{prefix}/{endpoint}"
                )

                self.assertEqual(
                    response.status_code,
                    409,
                )


if __name__ == "__main__":
    unittest.main()
