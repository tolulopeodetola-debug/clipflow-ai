import unittest

from unittest.mock import patch

from fastapi import HTTPException

from sqlalchemy import select, func

from app.models import (
    ClipAsset,
    Candidate,
    ReviewDecision,
)

from app.services import (
    clip_metadata_service as metadata,
)

from app.services import (
    clip_review_service as reviews,
)

import test_clip_review_service as review_tests


class ClipMetadataTests(unittest.TestCase):

    def setUp(self):

        self.fixture = (
            review_tests.ClipReviewTests()
        )

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        self.Session = self.fixture.Session

        self.clip_id = self.fixture.clip_id

        patcher = patch.object(
            metadata,
            "SessionLocal",
            self.Session,
        )

        patcher.start()

        self.addCleanup(patcher.stop)

    def update(self, updates):

        return metadata.update_clip_metadata(
            self.clip_id,
            updates,
        )

    def get_asset(self):

        with self.Session() as db:

            return db.get(
                ClipAsset,
                self.clip_id,
            )

    def expect_error(
        self,
        updates,
        status,
    ):

        with self.assertRaises(
            HTTPException
        ) as context:

            self.update(updates)

        self.assertEqual(
            context.exception.status_code,
            status,
        )

    def test_update_title(self):

        result = self.update({
            "title": "Updated title"
        })

        self.assertTrue(result["changed"])

        self.assertEqual(
            result["changed_fields"],
            ["title"],
        )

        self.assertEqual(
            self.get_asset().title,
            "Updated title",
        )

    def test_update_description(self):

        self.update({
            "description": "New description"
        })

        self.assertEqual(
            self.get_asset().description,
            "New description",
        )

    def test_update_all_fields(self):

        result = self.update({
            "title": "New title",
            "description": "New description",
            "hashtags": ["#Test"],
        })

        self.assertEqual(
            len(result["changed_fields"]),
            3,
        )

    def test_hashtag_normalization(self):

        self.update({
            "hashtags": [
                "TrueCrime",
                "#truecrime",
                " Storytelling ",
            ],
        })

        self.assertEqual(
            self.get_asset().hashtags,
            [
                "#TrueCrime",
                "#Storytelling",
            ],
        )

    def test_clear_description(self):

        self.update({
            "description": "Test"
        })

        self.update({
            "description": None
        })

        self.assertIsNone(
            self.get_asset().description
        )

    def test_clear_hashtags(self):

        self.update({
            "hashtags": ["#Test"]
        })

        self.update({
            "hashtags": []
        })

        self.assertEqual(
            self.get_asset().hashtags,
            [],
        )

    def test_empty_title_is_rejected(self):

        self.expect_error({
            "title": "   "
        }, 400)

    def test_null_title_is_rejected(self):

        self.expect_error({
            "title": None
        }, 400)

    def test_long_title_is_rejected(self):

        self.expect_error({
            "title": "a" * 501
        }, 400)

    def test_long_description_is_rejected(self):

        self.expect_error({
            "description": "a" * 5001
        }, 400)

    def test_invalid_hashtag_is_rejected(self):

        self.expect_error({
            "hashtags": ["#two words"]
        }, 400)

    def test_hashtag_limit(self):

        self.expect_error({
            "hashtags": [
                f"#tag{i}"
                for i in range(31)
            ]
        }, 400)

    def test_empty_update_is_rejected(self):

        self.expect_error({}, 400)

    def test_unsupported_field_is_rejected(self):

        self.expect_error({
            "review_status": "approved"
        }, 400)

    def test_approved_clip_is_locked(self):

        reviews.approve_clip(
            self.clip_id
        )

        self.expect_error({
            "title": "Unauthorized change"
        }, 409)

    def test_rejected_clip_is_locked(self):

        reviews.reject_clip(
            self.clip_id
        )

        self.expect_error({
            "title": "Unauthorized change"
        }, 409)

    def test_reopened_clip_can_be_edited(self):

        reviews.approve_clip(
            self.clip_id
        )

        reviews.reopen_clip(
            self.clip_id
        )

        result = self.update({
            "title": "Revised title"
        })

        self.assertTrue(result["changed"])

    def test_no_change_is_idempotent(self):

        original = self.get_asset()

        result = self.update({
            "title": original.title
        })

        self.assertFalse(result["changed"])

        self.assertEqual(
            result["changed_fields"],
            [],
        )

        self.assertEqual(
            self.get_asset().updated_at,
            original.updated_at,
        )

    def test_candidate_is_not_modified(self):

        self.update({
            "title": "Human edited title"
        })

        with self.Session() as db:

            candidate = db.scalar(
                select(Candidate)
            )

            self.assertEqual(
                candidate.title,
                "Test candidate",
            )

    def test_media_assets_are_not_modified(self):

        before = self.get_asset()

        self.update({
            "title": "New title"
        })

        after = self.get_asset()

        self.assertEqual(
            before.clip_path,
            after.clip_path,
        )

        self.assertEqual(
            before.caption_path,
            after.caption_path,
        )

        self.assertEqual(
            before.version,
            after.version,
        )

        self.assertEqual(
            before.file_size_bytes,
            after.file_size_bytes,
        )

    def test_edit_does_not_create_review(self):

        self.update({
            "title": "New title"
        })

        with self.Session() as db:

            count = db.scalar(
                select(func.count())
                .select_from(ReviewDecision)
            )

            self.assertEqual(count, 0)

    def test_transaction_rollback(self):

        original = self.get_asset().title

        with patch(
            "sqlalchemy.orm.Session.commit",
            side_effect=RuntimeError(
                "Simulated commit failure"
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.update({
                    "title": "Failed update"
                })

        self.assertEqual(
            self.get_asset().title,
            original,
        )


if __name__ == "__main__":
    unittest.main()
