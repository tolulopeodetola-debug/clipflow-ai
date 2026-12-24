"""Tests for V1.1 Test-Crowd Judge Panel, human overrides, 30-day Quarantine Bin, restore, and purge."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import select

import test_operator
from app.models import CleanupEvent, ClipAsset, QuarantinedClip, SourceProtection, Video
from app.services import quarantine_service
from app.services.quarantine_service import execute_quarantine_purge, restore_quarantined_clip
from app.services.test_crowd_service import cast_human_panel_decision, evaluate_clip_panel

PANEL_BASE = "http://testserver/api/v1/panel/"


class TestCrowdAndQuarantineTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = self.root / "storage"
        self.storage.mkdir(parents=True)
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()

        # Materialize clip files inside temp storage so move/restore/purge runs on real files
        for idx, clip in enumerate(self.clips):
            rel = Path("storage/processing_results/job_q/attempt_1/assets") / f"qclip_{idx}.mp4"
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(f"clip-bytes-{idx}".encode())
            ass_rel = rel.with_suffix(".ass")
            (self.root / ass_rel).write_text("[Script Info]\n", encoding="utf-8")
            clip.clip_path = str(rel)
            clip.caption_path = str(ass_rel)
            clip.file_size_bytes = p.stat().st_size
        self.db.commit()

    def test_personas_roster_covers_all_six_platforms(self):
        res = self.api.get(PANEL_BASE + "personas")
        self.assertEqual(res.status_code, 200)
        platforms = res.json()["platforms"]
        self.assertEqual(
            set(platforms.keys()),
            {"YouTube Shorts", "Instagram Reels", "TikTok", "Facebook Reels", "X", "Threads"},
        )
        for p, roster in platforms.items():
            self.assertEqual(len(roster), 5, f"Expected 5 panelists for {p}")

    def test_strong_clip_nominated_weak_clip_quarantined_restored_and_purged_after_30_days(self):
        now = datetime.now(timezone.utc)
        strong = self.clips[0]
        weak = self.clips[1]
        weak.quality_status = "failed"
        weak.duration_seconds = 5.0
        weak.title = "meh"
        self.db.commit()

        with patch.multiple(
            quarantine_service, BACKEND_DIR=self.root, STORAGE_DIR=self.storage.resolve()
        ):
            # 1. Strong clip passes YouTube Shorts test crowd -> NOMINATED
            nom = self.api.post(
                PANEL_BASE + f"clips/{strong.id}/judge",
                json={"platform": "YouTube Shorts", "use_ai": False, "auto_quarantine": True},
            )
            self.assertEqual(nom.status_code, 200, nom.text)
            nom_data = nom.json()
            self.assertEqual(nom_data["verdict"], "nominated")
            self.assertEqual(nom_data["effective_verdict"], "nominated")
            self.assertEqual(len(nom_data["votes"]), 5)
            self.assertIsNone(nom_data["quarantine"])

            # 2. Weak clip fails Instagram Reels test crowd -> auto-moved to 30-day quarantine folder
            orig_weak_file = self.root / weak.clip_path
            self.assertTrue(orig_weak_file.is_file())
            q_res = self.api.post(
                PANEL_BASE + f"clips/{weak.id}/judge",
                json={"platform": "Instagram Reels", "use_ai": False, "auto_quarantine": True},
            )
            self.assertEqual(q_res.status_code, 200, q_res.text)
            q_data = q_res.json()
            self.assertEqual(q_data["verdict"], "quarantined")
            self.assertIsNotNone(q_data["quarantine"])
            self.assertEqual(q_data["quarantine"]["status"], "quarantined")
            self.assertIn("storage/quarantine/", q_data["quarantine"]["quarantine_clip_path"])
            self.assertFalse(orig_weak_file.exists())
            self.assertTrue((self.root / q_data["quarantine"]["quarantine_clip_path"]).is_file())

            # 3. Quarantine list reports 1 active clip with ~30 days remaining
            q_list = self.api.get(PANEL_BASE + "quarantine").json()
            self.assertEqual(q_list["active_count"], 1)
            self.assertGreater(q_list["items"][0]["days_remaining"], 29.0)

            # 4. Human override to NOMINATED automatically restores clip back to original folder!
            ov = self.api.post(
                PANEL_BASE + f"sessions/{q_data['id']}/vote",
                json={
                    "vote": "nominate",
                    "score": 90,
                    "critique": "Actually fits our niche meme style",
                    "override_verdict": "nominated",
                    "override_reason": "Owner overrides test crowd",
                },
            )
            self.assertEqual(ov.status_code, 200, ov.text)
            ov_data = ov.json()
            self.assertEqual(ov_data["effective_verdict"], "nominated")
            self.assertEqual(ov_data["judge_mode"], "hybrid")
            self.assertEqual(len(ov_data["votes"]), 6)
            self.assertTrue(orig_weak_file.is_file())

            # 5. Re-quarantine via human override, then verify day 29 does NOT purge, day 31 DOES purge with tombstone
            ov2 = self.api.post(
                PANEL_BASE + f"sessions/{q_data['id']}/vote",
                json={"override_verdict": "quarantined", "override_reason": "Send back to 30-day bin"},
            )
            self.assertEqual(ov2.status_code, 200, ov2.text)
            q_path = self.root / ov2.json()["quarantine"]["quarantine_clip_path"]
            self.assertTrue(q_path.is_file())

            # Day 29: not expired yet -> 0 eligible
            self.db.expire_all()
            day29 = execute_quarantine_purge(
                self.db,
                self.workspace_id,
                dry_run=False,
                now=now + timedelta(days=29),
                storage_dir=self.storage,
                backend_dir=self.root,
            )
            self.assertEqual(day29["eligible_count"], 0)
            self.assertTrue(q_path.is_file())

            # Day 31 with pinned source -> protected!
            self.db.add(SourceProtection(video_id=self.video.id, pinned=True, changed_at=now))
            self.db.commit()
            day31_pinned = execute_quarantine_purge(
                self.db,
                self.workspace_id,
                dry_run=False,
                now=now + timedelta(days=31),
                storage_dir=self.storage,
                backend_dir=self.root,
            )
            self.assertEqual(day31_pinned["purged_count"], 0)
            self.assertTrue(q_path.is_file())

            # Unpin on day 31 -> purged cleanly with CleanupEvent tombstone!
            self.db.get(SourceProtection, self.video.id).pinned = False
            self.db.commit()
            day31 = execute_quarantine_purge(
                self.db,
                self.workspace_id,
                dry_run=False,
                now=now + timedelta(days=31),
                storage_dir=self.storage,
                backend_dir=self.root,
            )
            self.db.commit()
            self.assertEqual(day31["purged_count"], 1)
            self.assertFalse(q_path.exists())
            tombstones = self.db.scalars(select(CleanupEvent)).all()
            self.assertEqual(len(tombstones), 1)
            self.assertEqual(tombstones[0].status, "deleted")
            self.assertEqual(tombstones[0].clip_asset_id, weak.id)
