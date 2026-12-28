"""Tests for Hybrid Owner Direct Handoff and Owner Panel Override safety boundaries."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from sqlalchemy import select

import test_crowd_and_quarantine as fixture
from app.models import (
    AutopilotPolicy,
    Candidate,
    ClipScore,
    ContentRightsEvidenceRecord,
    ProcessingJob,
    ReviewDecision,
)
from app.services import autopilot_media_validation, local_inference, quarantine_service
from app.services.scoring_policy_service import ensure_default_policy, get_policy_snapshot
from app.services.delivery_journal import DeliveryBlocked
from app.services.test_crowd_service import require_nomination

DIST_BASE = "http://testserver/api/v1/distribution"


class OwnerDirectPublishTests(unittest.TestCase):
    def setUp(self):
        fixture.TestCrowdAndQuarantineTests.setUp(self)
        self.enterContext(
            patch.multiple(
                quarantine_service,
                BACKEND_DIR=self.root.resolve(),
                STORAGE_DIR=self.storage.resolve(),
            )
        )
        self.enterContext(
            patch.multiple(
                autopilot_media_validation,
                BACKEND_DIR=self.root.resolve(),
                RESULTS_DIR=(self.storage / "processing_results").resolve(),
            )
        )
        self.clip = self.clips[0]
        self.clip_id = self.clip.id
        candidate = self.db.get(Candidate, self.clip.candidate_id)
        job = self.db.get(ProcessingJob, candidate.processing_job_id)
        assets_dir = (
            self.storage / "processing_results" / job.id / f"attempt_{candidate.attempt_number}" / "assets"
        )
        assets_dir.mkdir(parents=True, exist_ok=True)
        real_bytes = (self.root / self.clip.clip_path).read_bytes()
        rel_mp4 = f"storage/processing_results/{job.id}/attempt_{candidate.attempt_number}/assets/{self.clip_id}.mp4"
        rel_ass = f"storage/processing_results/{job.id}/attempt_{candidate.attempt_number}/assets/{self.clip_id}.ass"
        (self.root / rel_mp4).write_bytes(real_bytes)
        (self.root / rel_ass).write_text("[Script Info]\nTitle: test\n", encoding="utf-8")
        self.clip.clip_path = rel_mp4
        self.clip.caption_path = rel_ass
        self.clip.file_size_bytes = len(real_bytes)
        self.db.commit()
        self.path = self.root / rel_mp4

    def _add_rights(self):
        now = datetime.now(timezone.utc)
        rec = ContentRightsEvidenceRecord(
            workspace_id=self.workspace_id,
            video_id=self.video.id,
            basis="owned",
            evidence_reference="Owner direct test rights",
            verified_by="Owner",
            editing_allowed=True,
            redistribution_allowed=True,
            commercial_use_allowed=True,
            verified_at=now,
            created_at=now,
        )
        self.db.add(rec)
        self.db.commit()
        return rec

    def _approve_clip(self):
        self.clip.review_status = "approved"
        self.db.add(
            ReviewDecision(
                clip_asset_id=self.clip_id,
                decision="approved",
                previous_status="pending_review",
                reason="Owner approved clip",
            )
        )
        self.db.commit()

    def test_owner_handoff_enforces_approval_and_rights_then_plans_without_observations(self):
        # 1. Ensure a final score exists with insufficient_evidence (simulating newly imported video with no 3-report observations)
        score = self.db.scalar(
            select(ClipScore).where(
                ClipScore.clip_asset_id == self.clip_id,
                ClipScore.scoring_stage == "final",
            )
        )
        if score is None:
            sp = ensure_default_policy(self.db, self.workspace_id)
            score = ClipScore(
                candidate_id=self.clip.candidate_id,
                clip_asset_id=self.clip_id,
                policy_id=sp.id,
                scoring_stage="final",
                eligibility_status="insufficient_evidence",
                evidence={},
                reasoning="No external observations recorded yet",
                blockers=[],
                model_name="qwen3.5:4b",
                scoring_engine_version="1.0",
                policy_snapshot=get_policy_snapshot(sp),
            )
            self.db.add(score)
        else:
            score.eligibility_status = "insufficient_evidence"
            score.overall_score = None
            score.confidence_score = None
        self.db.commit()

        # Fails closed without approval
        r1 = self.api.post(f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff", json={})
        self.assertEqual(r1.status_code, 409)

        # Approve, still fails closed without confirmed source rights
        self._approve_clip()
        r2 = self.api.post(f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff", json={})
        self.assertEqual(r2.status_code, 409)

        # Add source rights -> owner direct handoff succeeds and is idempotent!
        rights = self._add_rights()
        rights.evidence_reference = "Operator confirmed rights on import"
        self.db.commit()
        self.assertEqual(self.api.post(f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff", json={}).status_code, 409)
        health_url = "http://testserver/api/v1/operations/health"
        self.assertIn(rights.video_id, self.api.get(health_url).json()["legacy_permission_video_ids"])
        rights.evidence_reference = "Owner direct test rights"
        self.db.commit()
        self.assertNotIn(rights.video_id, self.api.get(health_url).json()["legacy_permission_video_ids"])
        decision = self.db.scalar(select(ReviewDecision).where(ReviewDecision.clip_asset_id == self.clip_id))
        decision.reviewer_type = "automation"
        self.db.commit()
        self.assertEqual(self.api.post(f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff", json={}).status_code, 409)
        decision.reviewer_type = "human"
        self.db.commit()
        r3 = self.api.post(
            f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff",
            json={"reason": "Owner verified rights and clip quality"},
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        handoff_id = r3.json()["handoff_id"]
        self.assertTrue(r3.json()["changed"])

        policy = self.db.scalar(select(AutopilotPolicy).where(AutopilotPolicy.workspace_id == self.workspace_id))
        self.assertFalse(policy.configuration["enabled"])
        r3_repeat = self.api.post(f"{DIST_BASE}/clips/{self.clip_id}/owner-handoff", json={})
        self.assertEqual(r3_repeat.status_code, 200)
        self.assertEqual(r3_repeat.json()["handoff_id"], handoff_id)
        self.assertFalse(r3_repeat.json()["changed"])

        # Create YouTube Shorts destination & schedule plan + preview
        dest = self.api.post(
            f"{DIST_BASE}/destinations",
            json={
                "platform": "YouTube Shorts",
                "handle": "owner_test_yt",
                "timezone_name": "America/Detroit",
                "daily_limit": 3,
                "spacing_minutes": 60,
            },
        ).json()
        planned_at = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
        plan_res = self.api.put(
            f"{DIST_BASE}/plans",
            json={
                "destination_id": dest["id"],
                "handoff_id": handoff_id,
                "planned_at": planned_at,
                "expected_updated_at": None,
            },
        )
        self.assertEqual(plan_res.status_code, 200, plan_res.text)
        plan_id = plan_res.json()["id"]

        yt_preview = self.api.post(
            f"{DIST_BASE}/plans/{plan_id}/youtube-preview",
            json={"privacy": "private", "made_for_kids": False, "synthetic_media": False},
        )
        self.assertEqual(yt_preview.status_code, 200, yt_preview.text)

        decision.reviewer_type = "automation"
        self.db.commit()
        self.assertEqual(self.api.get(f"{DIST_BASE}/plans/{plan_id}/download").status_code, 409)
        decision.reviewer_type = "human"
        self.db.commit()

        # Revoking rights immediately re-blocks the plan!
        rights.revoked = True
        rights.revoked_at = datetime.now(timezone.utc)
        rights.revocation_reason = "Rights withdrawn"
        self.db.commit()
        yt_blocked = self.api.post(
            f"{DIST_BASE}/plans/{plan_id}/youtube-preview",
            json={"privacy": "private", "made_for_kids": False, "synthetic_media": False},
        )
        self.assertEqual(yt_blocked.status_code, 409)

    def test_owner_panel_override_nominated_satisfies_delivery_while_preserving_media_integrity(self):
        def low_votes(path, clip, candidate, video_id, personas):
            return [
                dict(
                    persona_id=p.persona_id,
                    persona_name=p.name,
                    persona_role=p.role,
                    vote="pass",
                    score=45,
                    hook_reaction="Slow start",
                    critique="Needs tighter intro",
                )
                for p in personas
            ]

        with patch.object(local_inference, "panel", low_votes):
            panel_res = self.api.post(
                f"{fixture.PANEL_BASE}clips/{self.clip_id}/judge",
                json={"platform": "YouTube Shorts"},
            )
        self.assertEqual(panel_res.status_code, 200, panel_res.text)
        session_id = panel_res.json()["id"]
        self.assertEqual(panel_res.json()["verdict"], "quarantined")
        self.assertFalse(self.path.exists())

        # Blocked before owner override
        with self.assertRaises(DeliveryBlocked):
            require_nomination(self.db, self.workspace_id, self.clip_id, "YouTube Shorts", self.path)

        # Owner explicitly overrides verdict to nominated -> restores quarantined clip & satisfies gate!
        override = self.api.post(
            f"{fixture.PANEL_BASE}sessions/{session_id}/vote",
            json={
                "override_verdict": "nominated",
                "override_reason": "Owner manually approved for private YouTube test",
            },
        )
        self.assertEqual(override.status_code, 200, override.text)
        self.assertTrue(self.path.exists())
        require_nomination(self.db, self.workspace_id, self.clip_id, "YouTube Shorts", self.path)

        # Tampering with rendered media STILL fails closed even after owner override!
        self.path.write_bytes(b"tampered" + self.path.read_bytes()[8:])
        with self.assertRaises(DeliveryBlocked):
            require_nomination(self.db, self.workspace_id, self.clip_id, "YouTube Shorts", self.path)
