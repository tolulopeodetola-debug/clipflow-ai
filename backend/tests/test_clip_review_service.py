import unittest

from unittest.mock import patch

from sqlalchemy import (
    create_engine,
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
    clip_review_service as reviews,
)


class ClipReviewTests(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        Base.metadata.create_all(self.engine)

        self.Session = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        patcher = patch.object(
            reviews,
            "SessionLocal",
            self.Session,
        )

        patcher.start()

        self.addCleanup(patcher.stop)

        with self.Session() as db:

            workspace = Workspace(
                name="Review Test",
                slug="review-test",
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
                status="completed",
                current_stage="completed",
                progress=100,
                attempt_count=1,
            )

            db.add(job)
            db.flush()

            candidate = Candidate(
                processing_job_id=job.id,
                attempt_number=1,
                source_candidate_id=f"{video.id}_1",
                start_seconds=10,
                end_seconds=55,
                title="Test candidate",
                engagement_score=95,
            )

            db.add(candidate)
            db.flush()

            clip = ClipAsset(
                candidate_id=candidate.id,
                version=1,
                title="Test clip",
                clip_path="storage/test.mp4",
                caption_path="storage/test.ass",
                file_size_bytes=1000,
                duration_seconds=45,
                quality_status="passed",
                review_status="pending_review",
            )

            db.add(clip)
            db.commit()

            self.clip_id = clip.id

    def current_status(self):

        with self.Session() as db:

            clip = db.get(
                ClipAsset,
                self.clip_id,
            )

            return clip.review_status

    def review_count(self):

        with self.Session() as db:

            return db.scalar(
                select(func.count())
                .select_from(ReviewDecision)
            )

    def expect_error(
        self,
        callback,
        expected_status,
    ):

        with self.assertRaises(
            HTTPException
        ) as context:

            callback()

        self.assertEqual(
            context.exception.status_code,
            expected_status,
        )

    def test_approve_clip(self):

        result = reviews.approve_clip(
            self.clip_id,
            "Ready for publishing",
        )

        self.assertTrue(result["changed"])

        self.assertEqual(
            self.current_status(),
            "approved",
        )

        self.assertEqual(
            self.review_count(),
            1,
        )

        self.assertEqual(
            result["review"]["reason"],
            "Ready for publishing",
        )

    def test_reject_clip(self):

        reviews.reject_clip(
            self.clip_id,
            "Weak hook",
        )

        self.assertEqual(
            self.current_status(),
            "rejected",
        )

        self.assertEqual(
            self.review_count(),
            1,
        )

    def test_reopen_approved_clip(self):

        reviews.approve_clip(self.clip_id)

        reviews.reopen_clip(self.clip_id)

        self.assertEqual(
            self.current_status(),
            "pending_review",
        )

        self.assertEqual(
            self.review_count(),
            2,
        )

    def test_reopen_rejected_clip(self):

        reviews.reject_clip(self.clip_id)

        reviews.reopen_clip(self.clip_id)

        self.assertEqual(
            self.current_status(),
            "pending_review",
        )

    def test_duplicate_approval(self):

        reviews.approve_clip(self.clip_id)

        result = reviews.approve_clip(
            self.clip_id
        )

        self.assertFalse(result["changed"])

        self.assertEqual(
            self.review_count(),
            1,
        )

    def test_duplicate_rejection(self):

        reviews.reject_clip(self.clip_id)

        result = reviews.reject_clip(
            self.clip_id
        )

        self.assertFalse(result["changed"])

        self.assertEqual(
            self.review_count(),
            1,
        )

    def test_cannot_approve_rejected_clip(self):

        reviews.reject_clip(self.clip_id)

        self.expect_error(
            lambda: reviews.approve_clip(
                self.clip_id
            ),
            409,
        )

    def test_cannot_reject_approved_clip(self):

        reviews.approve_clip(self.clip_id)

        self.expect_error(
            lambda: reviews.reject_clip(
                self.clip_id
            ),
            409,
        )

    def test_cannot_reopen_pending_clip(self):

        self.expect_error(
            lambda: reviews.reopen_clip(
                self.clip_id
            ),
            409,
        )

        self.assertEqual(
            self.review_count(),
            0,
        )

    def test_failed_qc_cannot_be_approved(self):

        with self.Session() as db:

            clip = db.get(
                ClipAsset,
                self.clip_id,
            )

            clip.quality_status = "failed"
            clip.review_status = "not_ready"

            db.commit()

        self.expect_error(
            lambda: reviews.approve_clip(
                self.clip_id
            ),
            409,
        )

        self.assertEqual(
            self.review_count(),
            0,
        )

    def test_warning_clip_can_be_approved(self):

        with self.Session() as db:

            clip = db.get(
                ClipAsset,
                self.clip_id,
            )

            clip.quality_status = (
                "passed_with_warnings"
            )

            db.commit()

        reviews.approve_clip(self.clip_id)

        self.assertEqual(
            self.current_status(),
            "approved",
        )

    def test_review_history(self):

        reviews.approve_clip(self.clip_id)

        reviews.reopen_clip(self.clip_id)

        reviews.reject_clip(self.clip_id)

        history = reviews.get_review_history(
            self.clip_id
        )

        self.assertEqual(
            history["count"],
            3,
        )

        self.assertEqual(
            history["current_status"],
            "rejected",
        )

        self.assertEqual(
            [
                item["decision"]
                for item in history["reviews"]
            ],
            [
                "approved",
                "reopened",
                "rejected",
            ],
        )

    def test_missing_clip(self):

        self.expect_error(
            lambda: reviews.approve_clip(
                "00000000-0000-0000-0000-000000000000"
            ),
            404,
        )

    def test_invalid_clip_id(self):

        self.expect_error(
            lambda: reviews.approve_clip(
                "invalid"
            ),
            400,
        )

    def test_invalid_decision(self):

        self.expect_error(
            lambda: reviews.apply_review(
                self.clip_id,
                "publish",
            ),
            400,
        )

    def test_reason_length_validation(self):

        self.expect_error(
            lambda: reviews.approve_clip(
                self.clip_id,
                "a" * 2001,
            ),
            400,
        )

    def test_transaction_rollback(self):

        with patch(
            "sqlalchemy.orm.Session.commit",
            side_effect=RuntimeError(
                "Simulated database failure"
            ),
        ):

            with self.assertRaises(RuntimeError):

                reviews.approve_clip(
                    self.clip_id
                )

        self.assertEqual(
            self.current_status(),
            "pending_review",
        )

        self.assertEqual(
            self.review_count(),
            0,
        )


if __name__ == "__main__":
    unittest.main()
