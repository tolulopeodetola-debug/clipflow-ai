from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from sqlalchemy import select

import test_operator
from test_analytics_feedback import seed_verified_plan
from app.models import (
    CleanupEvent,
    ClipAsset,
    ContentRightsEvidenceRecord,
    LifecycleSettings,
    ProcessingJob,
    ReviewDecision,
    SourceEntry,
    SourceProtection,
    Video,
)
from app.services.analytics_feedback import record_snapshot
from app.services.replenishment_service import evaluate_refill, run_replenishment
from app.services.retention_service import cleanup_history, execute_cleanup, plan_cleanup


class ReplenishmentAndRetentionTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = self.root / "storage"
        for sub in ("uploads", "audio", "processing_results"):
            (self.storage / sub).mkdir(parents=True, exist_ok=True)
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()

    def _add_upload(self, filename: str, payload: bytes, *, niche: str | None = None, rights: bool = True):
        stored = f"{uuid4()}.mp4"
        path = self.storage / "uploads" / stored
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        now = datetime.now(timezone.utc)
        vid = Video(
            workspace_id=self.workspace_id,
            original_filename=filename,
            stored_filename=stored,
            file_size_bytes=len(payload),
        )
        self.db.add(vid)
        self.db.flush()
        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=vid.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity=f"sha256:{digest}",
                creator="Creator A",
                niche=niche,
                status="registered",
                detail="Test upload",
            )
        )
        if rights:
            self.db.add(
                ContentRightsEvidenceRecord(
                    workspace_id=self.workspace_id,
                    video_id=vid.id,
                    basis="owned",
                    evidence_reference="Local rights proof",
                    verified_by="Owner",
                    editing_allowed=True,
                    redistribution_allowed=True,
                    commercial_use_allowed=True,
                    verified_at=now,
                    created_at=now,
                )
            )
        self.db.commit()
        return vid, digest

    def test_idle_replenishment_blocks_then_executes_and_prevents_duplicates(self):
        now = datetime.now(timezone.utc)
        # Verify one published clip so workspace has verified publication state
        _, _, plan = seed_verified_plan(
            self.db, self.workspace_id, self.clips[0].id, planned_at=now - timedelta(days=2)
        )
        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=self.video.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity="sha256:" + "1" * 64,
                niche="ai-news",
                status="registered",
                detail="Base upload",
            )
        )
        self.db.commit()
        record_snapshot(
            self.db,
            self.workspace_id,
            plan_id=plan.id,
            observed_at=now - timedelta(hours=30),
            views=5000,
            retention_pct=82.0,
        )
        self.db.commit()

        # Two candidate uploads: one in proven high-performing niche, one uncategorized
        v_other, _ = self._add_upload("generic.mp4", b"video-generic", niche="other")
        v_top, top_hash = self._add_upload("top-niche.mp4", b"video-ai-news", niche="ai-news")
        now = datetime.now(timezone.utc) + timedelta(seconds=1)

        # Set activity 20h ago (still < 24h idle_hours -> blocked)
        prefs = LifecycleSettings(
            workspace_id=self.workspace_id,
            idle_hours=24,
            original_days=90,
            clip_days=90,
            audio_days=7,
            last_activity=now - timedelta(hours=20),
        )
        self.db.add(prefs)
        self.db.commit()

        blocked = evaluate_refill(self.db, self.workspace_id, now=now, upload_dir=self.storage / "uploads")
        self.assertIn("recent_workspace_activity", blocked["blockers"])
        self.assertFalse(blocked["ready"])

        # Advance past 24h idle boundary -> ready and ranks verified niche first
        prefs.last_activity = now - timedelta(hours=25)
        self.db.commit()

        preview = run_replenishment(
            self.db, self.workspace_id, dry_run=True, now=now, upload_dir=self.storage / "uploads"
        )
        self.assertEqual(preview["run"]["status"], "previewed")
        self.assertEqual(preview["run"]["selected_video_id"], v_top.id)
        self.assertEqual(preview["enqueued"], 0)

        executed = run_replenishment(
            self.db, self.workspace_id, dry_run=False, now=now, upload_dir=self.storage / "uploads"
        )
        self.assertEqual(executed["run"]["status"], "enqueued")
        self.assertEqual(executed["enqueued"], 1)
        self.assertIsNotNone(executed["run"]["created_job_id"])

        # Immediately running again is blocked by the newly queued processing job!
        again = evaluate_refill(self.db, self.workspace_id, now=now, upload_dir=self.storage / "uploads")
        self.assertIn("processing_pending", again["blockers"])

        # Complete the job and add a duplicate re-upload of v_top -> deduplicated!
        job = self.db.get(ProcessingJob, executed["run"]["created_job_id"])
        job.status = "completed"
        self.db.commit()

        v_dup, _ = self._add_upload("reupload-copy.mp4", b"video-ai-news", niche="ai-news")
        next_eval = evaluate_refill(self.db, self.workspace_id, now=now, upload_dir=self.storage / "uploads")
        candidate_ids = [c["video_id"] for c in next_eval["candidates"]]
        self.assertNotIn(v_dup.id, candidate_ids)
        self.assertIn(v_other.id, candidate_ids)

        # Tombstone deduplication: even if a hash was tombstoned after cleanup, never re-enqueue
        self.db.add(
            CleanupEvent(
                workspace_id=self.workspace_id,
                executed_at=now,
                dry_run=False,
                artifact_type="original_video",
                video_id=v_other.id,
                relative_path="storage/uploads/old.mp4",
                file_size_bytes=12,
                sha256=hashlib.sha256(b"video-generic").hexdigest(),
                reason="Expired",
                status="deleted",
                tombstone_json={"preserved": True},
            )
        )
        self.db.commit()
        after_tombstone = evaluate_refill(
            self.db, self.workspace_id, now=now, upload_dir=self.storage / "uploads"
        )
        self.assertEqual(after_tombstone["candidates"], [])

    def test_retention_cleanup_protects_pinned_and_writes_tombstones(self):
        now = datetime.now(timezone.utc)
        old_time = now - timedelta(days=120)

        # Place real files inside temp storage matching the seeded video + clips
        orig_path = self.storage / "uploads" / self.video.stored_filename
        orig_path.write_bytes(b"original-bytes-1234567890")
        self.video.created_at = old_time
        audio_path = self.storage / "audio" / f"{self.video.id}.wav"
        audio_path.write_bytes(b"intermediate-audio-bytes")

        job = self.db.scalar(select(ProcessingJob).where(ProcessingJob.video_id == self.video.id))
        job.finished_at = old_time

        clip_paths = []
        for idx, clip in enumerate(self.clips):
            clip.review_status = "approved"
            p = self.root / clip.clip_path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(f"rendered-clip-{idx}".encode())
            clip_paths.append(p)
            seed_verified_plan(
                self.db,
                self.workspace_id,
                clip.id,
                planned_at=old_time,
                remote_id=f"yt_ver_{idx}",
            )
        self.db.commit()

        # Pinned video must protect EVERYTHING (audio, clips, original)
        self.db.add(SourceProtection(video_id=self.video.id, pinned=True, changed_at=now))
        self.db.commit()
        pinned_plan = plan_cleanup(
            self.db, self.workspace_id, now=now, storage_dir=self.storage, backend_dir=self.root
        )
        self.assertEqual(pinned_plan["eligible_count"], 0)

        # Unpin -> all 4 files (1 audio + 2 published clips + 1 original) become eligible
        self.db.get(SourceProtection, self.video.id).pinned = False
        self.db.commit()

        dry = execute_cleanup(
            self.db, self.workspace_id, dry_run=True, now=now, storage_dir=self.storage, backend_dir=self.root
        )
        self.assertEqual(dry["deleted_count"], 0)
        self.assertEqual(len(dry["events"]), 4)
        self.assertTrue(orig_path.exists() and audio_path.exists())

        # Real cleanup in isolated temp storage removes files and preserves tombstones & DB intelligence
        real = execute_cleanup(
            self.db, self.workspace_id, dry_run=False, now=now, storage_dir=self.storage, backend_dir=self.root
        )
        self.db.commit()
        self.assertEqual(real["deleted_count"], 4)
        self.assertGreater(real["reclaimed_bytes"], 0)
        self.assertFalse(orig_path.exists())
        self.assertFalse(audio_path.exists())
        self.assertTrue(all(not p.exists() for p in clip_paths))

        # Historical DB intelligence (video, clips, reviews, tombstones) remains intact!
        self.assertIsNotNone(self.db.get(Video, self.video.id))
        self.assertEqual(len(self.db.scalars(select(ReviewDecision)).all()), 2)
        history = cleanup_history(self.db, self.workspace_id)
        deleted_events = [e for e in history if e["status"] == "deleted"]
        self.assertEqual(len(deleted_events), 4)
        self.assertTrue(all(e["sha256"] for e in deleted_events))
