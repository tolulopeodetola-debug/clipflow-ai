import unittest
import tempfile

from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app.models import ClipAsset

from app.services import (
    clip_delivery_service as delivery,
)

from app.services import (
    clip_review_service as reviews,
)

import test_clip_review_service as review_tests


class ClipDeliveryTests(unittest.TestCase):

    def setUp(self):

        self.fixture = review_tests.ClipReviewTests()

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        self.Session = self.fixture.Session
        self.clip_id = self.fixture.clip_id

        session_patch = patch.object(
            delivery,
            "SessionLocal",
            self.Session,
        )

        session_patch.start()

        self.addCleanup(session_patch.stop)

        directory = tempfile.TemporaryDirectory()

        self.addCleanup(directory.cleanup)

        self.media = (
            Path(directory.name) / "clip.mp4"
        )

        self.media.write_bytes(
            b"x" * 1000
        )

        self.path_patch = patch.object(
            delivery,
            "get_clip_preview_path",
            return_value=self.media,
        )

        self.preview = self.path_patch.start()

        self.addCleanup(
            self.path_patch.stop
        )

    def readiness(self):

        return delivery.get_publishing_readiness(
            self.clip_id
        )

    def approve(self):

        reviews.approve_clip(self.clip_id)

    def test_pending_clip_not_ready(self):

        result = self.readiness()

        self.assertFalse(result["ready"])

        self.assertIn(
            "approved",
            result["blockers"],
        )

    def test_approved_clip_ready(self):

        self.approve()

        result = self.readiness()

        self.assertTrue(result["ready"])

        self.assertEqual(
            result["blockers"],
            [],
        )

    def test_reopened_clip_not_ready(self):

        self.approve()

        reviews.reopen_clip(self.clip_id)

        self.assertFalse(
            self.readiness()["ready"]
        )

    def test_rejected_clip_not_ready(self):

        reviews.reject_clip(self.clip_id)

        self.assertFalse(
            self.readiness()["ready"]
        )

    def test_missing_media_blocks_readiness(self):

        self.approve()

        self.preview.side_effect = HTTPException(
            status_code=404,
            detail="Missing media",
        )

        result = self.readiness()

        self.assertFalse(result["ready"])

        self.assertIn(
            "media_available",
            result["blockers"],
        )

    def test_invalid_file_size_blocks_readiness(self):

        self.approve()

        self.media.write_bytes(
            b"x" * 500
        )

        result = self.readiness()

        self.assertFalse(result["ready"])

        self.assertIn(
            "media_size_valid",
            result["blockers"],
        )

    def test_failed_quality_blocks_readiness(self):

        with self.Session() as db:

            clip = db.get(
                ClipAsset,
                self.clip_id,
            )

            clip.quality_status = "failed"
            clip.review_status = "not_ready"

            db.commit()

        result = self.readiness()

        self.assertFalse(result["ready"])

        self.assertIn(
            "quality_accepted",
            result["blockers"],
        )

    def test_quality_warning_is_allowed(self):

        with self.Session() as db:

            clip = db.get(
                ClipAsset,
                self.clip_id,
            )

            clip.quality_status = (
                "passed_with_warnings"
            )

            db.commit()

        self.approve()

        result = self.readiness()

        self.assertTrue(result["ready"])

        self.assertIn(
            "Clip passed quality control with warnings.",
            result["warnings"],
        )

    def test_optional_metadata_not_required(self):

        self.approve()

        result = self.readiness()

        self.assertTrue(result["ready"])

        self.assertIn(
            "No publishing description supplied.",
            result["warnings"],
        )

    def test_ready_list_excludes_pending(self):

        result = delivery.list_publishing_ready()

        self.assertEqual(
            result["total"],
            0,
        )

    def test_approval_alone_does_not_enable_export(self):
        self.approve()
        self.assertTrue(self.readiness()["ready"])
        self.assertFalse(self.readiness()["export_ready"])
        self.assertEqual(delivery.list_publishing_ready()["total"], 0)
        with self.assertRaises(HTTPException) as exc:
            delivery.get_download_asset(self.clip_id)
        self.assertEqual(exc.exception.status_code, 409)

    @patch.object(delivery, "export_readiness", return_value={"export_ready": True})
    def test_ready_list_includes_approved(self, check):

        self.approve()

        result = delivery.list_publishing_ready()

        self.assertEqual(
            result["total"],
            1,
        )

        self.assertEqual(
            result["clips"][0]["clip_id"],
            self.clip_id,
        )

    def test_ready_list_excludes_missing_media(self):

        self.approve()

        self.preview.side_effect = HTTPException(
            status_code=404,
            detail="Missing media",
        )

        result = delivery.list_publishing_ready()

        self.assertEqual(
            result["total"],
            0,
        )

    @patch.object(delivery, "export_readiness", return_value={"export_ready": True})
    def test_ready_list_pagination(self, check):

        self.approve()

        result = delivery.list_publishing_ready(
            page=2,
            page_size=1,
        )

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["total_pages"], 1)

    @patch.object(delivery, "get_publishing_readiness", return_value={"export_ready": True})
    def test_download_asset(self, check):

        result = delivery.get_download_asset(
            self.clip_id
        )

        self.assertEqual(
            result["path"],
            self.media,
        )

        self.assertEqual(
            result["filename"],
            f"clipflow-{self.clip_id}.mp4",
        )

    def test_invalid_identifier(self):

        with self.assertRaises(
            HTTPException
        ) as context:

            delivery.get_publishing_readiness(
                "invalid"
            )

        self.assertEqual(
            context.exception.status_code,
            400,
        )

    def test_missing_clip(self):

        with self.assertRaises(
            HTTPException
        ) as context:

            delivery.get_publishing_readiness(
                "00000000-0000-0000-0000-000000000000"
            )

        self.assertEqual(
            context.exception.status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main()
