import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, event
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models import Workspace, Video
from app.main import app
from app.db.session import get_db
from app.services import video_service


class VideoAPITests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()

        self.root = Path(self.temp_dir.name)

        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir()

        self.engine = create_engine(
            f"sqlite:///{self.root / 'test.db'}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(bind=self.engine)

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        self.session_patch = patch.object(
            video_service,
            "SessionLocal",
            self.SessionLocal,
        )

        self.storage_patch = patch.object(
            video_service,
            "UPLOAD_DIR",
            self.upload_dir,
        )

        self.session_patch.start()
        self.storage_patch.start()

        def session():
            with self.SessionLocal() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: session}))
        self.client = TestClient(app)

        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.session_patch.stop)
        self.addCleanup(self.storage_patch.stop)
        self.addCleanup(self.client.close)

        # Test upload transport and persistence.
        # These bytes are not a playable MP4 video.
        self.video_bytes = b"clipflow-test-video-content"

    def upload_video(self, filename="test_video.mp4"):
        return self.client.post(
            "/api/v1/videos/upload",
            files={
                "file": (
                    filename,
                    self.video_bytes,
                    "video/mp4",
                )
            },
        )

    def test_upload_persists_video_and_file(self):
        response = self.upload_video()

        self.assertEqual(response.status_code, 200)

        data = response.json()

        with self.SessionLocal() as db:
            video = db.get(Video, data["video_id"])

            self.assertIsNotNone(video)
            self.assertEqual(
                video.original_filename,
                "test_video.mp4",
            )
            self.assertEqual(
                video.file_size_bytes,
                len(self.video_bytes),
            )
            self.assertEqual(video.status, "uploaded")
            self.assertEqual(video.source_type, "upload")
            self.assertEqual(video.workspace.slug, "default")

            stored_path = (
                self.upload_dir / video.stored_filename
            )

            self.assertTrue(stored_path.is_file())
            self.assertEqual(
                stored_path.read_bytes(),
                self.video_bytes,
            )

    def test_uploaded_video_appears_in_listing(self):
        upload = self.upload_video()

        self.assertEqual(upload.status_code, 200)

        response = self.client.get("/api/v1/videos")

        self.assertEqual(response.status_code, 200)

        data = response.json()

        self.assertEqual(data["count"], 1)

        self.assertEqual(
            data["videos"][0]["video_id"],
            upload.json()["video_id"],
        )

        self.assertIn(
            "created_at",
            data["videos"][0],
        )

    def test_uploaded_video_can_be_retrieved(self):
        upload = self.upload_video()

        self.assertEqual(upload.status_code, 200)

        video_id = upload.json()["video_id"]

        response = self.client.get(
            f"/api/v1/videos/{video_id}/file"
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.headers["content-type"],
            "video/mp4",
        )

        self.assertEqual(
            response.content,
            self.video_bytes,
        )

    def test_multiple_uploads_share_default_workspace(self):
        first = self.upload_video("first.mp4")
        second = self.upload_video("second.mp4")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        with self.SessionLocal() as db:
            workspaces = db.scalars(
                select(Workspace)
            ).all()

            videos = db.scalars(
                select(Video)
            ).all()

            self.assertEqual(len(workspaces), 1)
            self.assertEqual(len(videos), 2)

            self.assertNotEqual(
                videos[0].id,
                videos[1].id,
            )

            self.assertEqual(
                videos[0].workspace_id,
                videos[1].workspace_id,
            )

    def test_unsupported_format_is_rejected(self):
        response = self.upload_video("invalid.txt")

        self.assertEqual(response.status_code, 400)

        self.assert_no_saved_videos()

    def test_empty_upload_is_rejected(self):
        response = self.client.post(
            "/api/v1/videos/upload",
            files={
                "file": (
                    "empty.mp4",
                    b"",
                    "video/mp4",
                )
            },
        )

        self.assertEqual(response.status_code, 400)

        self.assert_no_saved_videos()

    def test_oversized_upload_is_rejected(self):
        with patch.object(
            video_service,
            "MAX_FILE_SIZE",
            10,
        ):
            response = self.upload_video()

        self.assertEqual(response.status_code, 413)

        self.assert_no_saved_videos()

    def test_database_failure_removes_uploaded_file(self):
        from sqlalchemy.exc import SQLAlchemyError

        with patch.object(
            video_service,
            "get_default_workspace",
            side_effect=SQLAlchemyError(
                "Simulated database failure"
            ),
        ):
            response = self.upload_video()

        self.assertEqual(response.status_code, 500)

        self.assert_no_saved_videos()

    def assert_no_saved_videos(self):
        with self.SessionLocal() as db:
            videos = db.scalars(
                select(Video)
            ).all()

            self.assertEqual(len(videos), 0)

        self.assertEqual(
            list(self.upload_dir.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
