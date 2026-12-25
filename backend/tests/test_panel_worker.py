import unittest
from unittest.mock import patch

from sqlalchemy.orm import sessionmaker
import test_panel_safety as fixture
from test_crowd_and_quarantine import PANEL_BASE
from app.services import local_inference
from app.workers.panel_worker import run_cycle


class Worker(unittest.TestCase):
    def setUp(self):
        fixture.PanelSafety.setUp(self)
        self.factory = sessionmaker(self.db.get_bind(), autoflush=False)
        for clip in self.clips:
            clip.review_status = "pending_review" if clip.id == self.clip_id else "rejected"
        self.db.commit()
        self.winners = set()
        self.model = self.enterContext(patch.object(local_inference, "panel", side_effect=self.votes))

    def votes(self, path, clip, candidate, video_id, personas):
        return [dict(persona_id=p.persona_id, persona_name=p.name, persona_role=p.role,
                     vote="nominate" if p.platform in self.winners else "pass", score=80,
                     hook_reaction="Clear", critique="Test") for p in personas]

    def cycle(self, execute=True, limit=2):
        return run_cycle(self.factory, self.workspace_id, platforms=["X", "Threads"],
                         execute=execute, limit=limit, quarantine=True)

    def test_preview_then_resume_then_quarantine_once(self):
        self.assertEqual(self.cycle(False)["pending"], 2)
        self.model.assert_not_called()
        self.assertEqual(self.cycle(limit=1)["judged"], 1)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.cycle()["quarantined"], 1)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.cycle()["pending"], 0)
        self.assertEqual(self.model.call_count, 2)

    def test_single_winner_preserves_file(self):
        self.winners.add("Threads")
        self.assertEqual(self.cycle()["judged"], 2)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.cycle()["pending"], 0)

    def test_failure_stays_pending(self):
        self.model.side_effect = ValueError()
        self.assertEqual(len(self.cycle()["errors"]), 2)
        self.assertEqual(self.cycle(False)["pending"], 2)
        self.assertTrue(self.path.exists())

    def test_other_workspace_is_empty(self):
        self.assertEqual(run_cycle(self.factory, "other")["pending"], 0)

    def test_pause_flags_block_worker_and_reject_unknown_targets(self):
        from app.services import worker_controls
        base = PANEL_BASE + "controls"
        with patch.object(worker_controls, "ROOT", self.storage / "flags"):
            self.assertEqual(self.api.post(base, json={"target": "../media", "paused": True}).status_code, 409)
            self.assertTrue(self.api.post(base, json={"target": "panels", "paused": True}).json()["panels"])
            self.assertTrue(self.cycle()["paused"])
            self.model.assert_not_called()
            worker_controls.set_paused("X", True)
            self.assertTrue(worker_controls.publishing_paused("X"))
            self.assertFalse(worker_controls.publishing_paused("Threads"))
            worker_controls.set_paused("publishing", True)
            self.assertTrue(worker_controls.publishing_paused("Threads"))
            self.assertFalse(self.api.post(base, json={"target": "panels", "paused": False}).json()["panels"])

    def test_shortlist_requires_current_render_and_excludes_booked(self):
        from test_analytics_feedback import seed_verified_plan
        from isolated_data import seed_panel
        self.clips[0].review_status = "approved"
        dest, _, plan = seed_verified_plan(self.db, self.workspace_id, self.clip_id, verified=False)
        seed_panel(self.db, self.workspace_id, self.clips[0], self.path, dest.platform)
        self.db.commit()

        def picks():
            response = self.api.get(PANEL_BASE + "shortlist", params={"platform": dest.platform})
            self.assertEqual(response.status_code, 200)
            return response.json()["destinations"][0]["picks"]

        self.assertEqual(picks(), [])
        plan.status = "cancelled"
        self.db.commit()
        self.assertEqual(picks()[0]["clip_id"], self.clip_id)
        self.path.write_bytes(b"changed")
        self.assertEqual(picks(), [])

    def test_metrics_due_only_when_verified_and_no_observation_in_window(self):
        from datetime import datetime, timedelta, timezone
        from test_analytics_feedback import seed_verified_plan
        from app.services.analytics_feedback import record_snapshot
        from app.workers import feedback_worker
        now = datetime.now(timezone.utc)
        _, _, plan = seed_verified_plan(self.db, self.workspace_id, self.clip_id,
                                         planned_at=now - timedelta(hours=26))
        def preview(when):
            return feedback_worker.run_cycle(self.factory, self.workspace_id, now=when)["batch"]
        self.assertEqual(preview(now - timedelta(hours=26)), [])
        self.assertEqual(preview(now - timedelta(hours=20))[0]["hours"], 1)
        self.assertEqual(preview(now)[0]["hours"], 24)
        record_snapshot(self.db, self.workspace_id, plan_id=plan.id, observed_at=now, views=10)
        self.db.commit()
        self.assertEqual(preview(now), [])
        self.assertEqual(preview(now + timedelta(days=7))[0]["hours"], 168)
        self.assertEqual(preview(now + timedelta(days=30))[0]["hours"], 720)

    def test_generation_pause_stops_claims(self):
        from app.services import worker_controls, processing_job_service
        with patch.object(worker_controls, "ROOT", self.storage / "flags"), patch.object(
                processing_job_service, "SessionLocal", self.factory), patch.object(
                processing_job_service, "begin_queue_transaction") as begin:
            worker_controls.set_paused("generation", True)
            self.assertIsNone(processing_job_service.claim_next_job())
            begin.assert_called_once()

    def test_feedback_execution_is_opt_in_and_paused_before_provider_call(self):
        from test_analytics_feedback import seed_verified_plan
        from app.services import worker_controls
        from app.workers import feedback_worker
        seed_verified_plan(self.db, self.workspace_id, self.clip_id)
        with patch.object(worker_controls, "ROOT", self.storage / "flags"), patch.object(
                feedback_worker, "sync_plan_metrics") as sync:
            self.assertEqual(feedback_worker.run_cycle(self.factory, self.workspace_id)["due"], 1)
            worker_controls.set_paused("feedback", True)
            self.assertTrue(feedback_worker.run_cycle(self.factory, self.workspace_id, execute=True)["paused"])
            sync.assert_not_called()
            worker_controls.set_paused("feedback", False)
            self.assertEqual(feedback_worker.run_cycle(self.factory, self.workspace_id, execute=True)["synced"], 1)
            sync.assert_called_once()
