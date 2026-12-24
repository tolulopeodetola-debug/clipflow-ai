from datetime import datetime, timedelta, timezone
import unittest
from uuid import uuid4

import test_operator
from app.api.lifecycle import activity_window
from app.models import LifecycleSettings

BASE = "http://testserver/api/v1/operations/"


class LifecycleTests(unittest.TestCase):
    setUp = test_operator.OperatorTests.setUp

    def test_defaults_changes_and_stale_write(self):
        state = self.api.get(BASE + "inventory").json()
        self.assertEqual(state["retention_days"], {"originals":90,"published_clips":90,"intermediate_audio":7})
        body = dict(version=0, idle_hours=36, original_days=60, clip_days=120, audio_days=4)
        self.assertEqual(self.api.put(BASE + "settings", json=body).status_code, 200)
        self.assertEqual(self.api.put(BASE + "settings", json=body).status_code, 409)
        state = self.api.get(BASE + "inventory").json()
        self.assertEqual(state["retention_days"]["published_clips"], 120)
        self.assertEqual(state["idle_hours"], 36)
        self.assertFalse(state["deletion_enabled"])
        self.assertEqual(state["deletable_files"], 0)

    def test_invalid_settings_and_unsupported_deletion(self):
        body = dict(version=0, idle_hours=24, original_days=90, clip_days=90, audio_days=7)
        for bad in [dict(idle_hours=23),dict(idle_hours=37),dict(clip_days=0),
                    dict(audio_days=True),dict(deletion_enabled=True)]:
            self.assertEqual(self.api.put(BASE + "settings",json={**body,**bad}).status_code,422)

    def test_idle_boundary_and_read_only_polling(self):
        now = datetime.now(timezone.utc)
        record = LifecycleSettings(idle_hours=24)
        self.assertFalse(activity_window(record,now)["elapsed"])
        record.last_activity = now - timedelta(hours=24)
        self.assertTrue(activity_window(record, now)["elapsed"])
        self.assertFalse(activity_window(record, now - timedelta(seconds=1))["elapsed"])
        self.assertTrue(self.api.post(BASE + "activity").json()["recorded"])
        report = self.api.get(BASE + "refill").json()
        self.assertIn("recent_workspace_activity",report["blockers"])
        self.assertEqual(report["activity"], self.api.get(BASE + "refill").json()["activity"])
        self.assertEqual(report["enqueued"],0)

    def test_pin_and_unpin(self):
        for requested in [True, True, False]:
            response = self.api.put(BASE + f"videos/{self.video_id}/pin",json={"pinned":requested})
            self.assertEqual(response.status_code,200)
            state = self.api.get(BASE + "inventory").json()
            self.assertEqual(self.video_id in state["pinned_video_ids"],requested)
        self.assertEqual(self.api.put(BASE + f"videos/{uuid4()}/pin",json={"pinned":True}).status_code,404)

    def test_protection_preview_stays_read_only_after_threshold(self):
        from app.models import Video, ProcessingJob
        from sqlalchemy import select
        video = self.db.get(Video, self.video_id)
        video.created_at = datetime.now(timezone.utc) - timedelta(days=120)
        job = self.db.scalar(select(ProcessingJob))
        job.status = "interrupted"
        self.db.commit()
        self.api.put(BASE + "videos/" + self.video_id + "/pin", json={"pinned":True})
        result = self.api.get(BASE + "inventory").json()
        row = next(r for r in result["protection"] if r["video_id"] == self.video_id)
        self.assertTrue(row["protected"])
        self.assertNotIn("original_retention_window", row["reasons"])
        for marker in ("review_pending","pinned","processing_pending","publication_unverified",
                       "recovery_checks_pending"):
            self.assertIn(marker,row["reasons"])
        self.assertFalse(result["deletion_enabled"])
