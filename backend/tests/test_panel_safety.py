"""Exercise real storage and delivery gates with deterministic vision responses."""
import unittest
from unittest.mock import patch

import test_crowd_and_quarantine as fixture
from app.services import local_inference, quarantine_service
from app.services.delivery_journal import DeliveryBlocked
from app.services.test_crowd_service import require_nomination


class PanelSafety(unittest.TestCase):
    def setUp(self):
        fixture.TestCrowdAndQuarantineTests.setUp(self)
        self.enterContext(patch.multiple(quarantine_service, BACKEND_DIR=self.root.resolve(), STORAGE_DIR=self.storage.resolve()))
        self.clip_id = self.clips[0].id
        self.path = self.root / self.clips[0].clip_path
        self.url = fixture.PANEL_BASE + f"clips/{self.clip_id}/judge"

    def judge(self, platform, count):
        def votes(path, clip, candidate, video_id, personas):
            return [dict(persona_id=p.persona_id, persona_name=p.name, persona_role=p.role,
                         vote="nominate" if i < count else "pass", score=75,
                         hook_reaction="Clear", critique="Test") for i, p in enumerate(personas)]
        with patch.object(local_inference, "panel", votes):
            result = self.api.post(self.url, json={"platform": platform})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def gate(self, platform):
        require_nomination(self.db, self.workspace_id, self.clip_id, platform, self.path)

    def test_win_then_loss_preserves_media_and_blocks_wrong_platform_and_changed_render(self):
        self.judge("YouTube Shorts", 3)
        self.judge("Instagram Reels", 2)
        self.assertTrue(self.path.exists())
        self.gate("YouTube Shorts")
        with self.assertRaises(DeliveryBlocked):
            self.gate("Instagram Reels")
        self.path.write_bytes(b"x" * self.path.stat().st_size)
        with self.assertRaises(DeliveryBlocked):
            self.gate("YouTube Shorts")

    def test_later_win_restores_automatic_quarantine(self):
        self.judge("X", 2)
        self.assertFalse(self.path.exists())
        self.judge("Threads", 4)
        self.assertTrue(self.path.exists())
        self.gate("Threads")

    def test_inference_failure_preserves_previous_result(self):
        self.judge("X", 5)
        with patch.object(local_inference, "panel", side_effect=ValueError):
            response = self.api.post(self.url, json={"platform": "X"})
        self.assertEqual(response.status_code, 409)
        self.gate("X")

    def test_threshold_cannot_authorize_minority(self):
        response = self.api.post(self.url, json={"platform": "X", "nomination_threshold": 40})
        self.assertEqual(response.status_code, 422)

    def test_modified_quarantine_file_never_becomes_eligible(self):
        from datetime import datetime, timedelta, timezone
        result = self.judge("X", 0)
        target = self.root / result["quarantine"]["quarantine_clip_path"]
        target.write_bytes(b"changed")
        preview = quarantine_service.execute_quarantine_purge(
            self.db, self.workspace_id, dry_run=True,
            now=datetime.now(timezone.utc) + timedelta(days=31))
        self.assertEqual(preview["eligible_count"], 0)
        self.assertTrue(target.exists())

    def test_rollback_restores_video_and_caption(self):
        quarantine_service.quarantine_clip(self.db, self.workspace_id, self.clip_id, reason="test")
        self.assertFalse(self.path.exists())
        self.db.rollback()
        self.assertTrue(self.path.is_file())
        self.assertTrue(self.path.with_suffix(".ass").is_file())

    def test_purge_preview_route_is_reachable_and_read_only(self):
        result = self.judge("X", 0)
        target = self.root / result["quarantine"]["quarantine_clip_path"]
        response = self.api.post(fixture.PANEL_BASE + "quarantine/purge", json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["dry_run"])
        self.assertEqual(response.json()["eligible_bytes"], 0)
        self.assertTrue(target.exists())
