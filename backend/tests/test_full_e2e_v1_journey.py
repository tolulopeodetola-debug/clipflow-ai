"""Full V1 north-star end-to-end journey test (credentials -> publish -> reconcile -> metrics -> refill -> cleanup)."""
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import test_operator
from test_analytics_feedback import seed_verified_plan
from test_youtube_delivery import Store
from app.models import (
    ClipAsset,
    ContentRightsEvidenceRecord,
    Destination,
    DestinationConnection,
    LifecycleSettings,
    ProcessingJob,
    SourceEntry,
    Video,
)
from app.services import autopilot_media_validation as media_val
from app.services.delivery_journal import DeliveryBlocked
from app.services.provider_registry import (
    connect_destination,
    disconnect_destination,
    dispatch_plan,
    reconcile_plan,
    sync_plan_metrics,
)
from app.services.replenishment_service import run_replenishment
from app.services.retention_service import execute_cleanup
from app.workers.delivery_worker import run_delivery_cycle

DIST_BASE = "http://testserver/api/v1/distribution/"
SRC_BASE = "http://testserver/api/v1/sources/"
OPS_BASE = "http://testserver/api/v1/operations/"


class FullV1NorthStarJourneyTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.store = Store()
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()
        self.factory = sessionmaker(bind=self.db.get_bind())

    def test_credentials_status_and_niche_ranking_endpoints(self):
        with patch.dict(
            os.environ,
            {
                "CLIPFLOW_LIVE_PUBLISHING_ENABLED": "0",
                "OPENAI_API_KEY": "",
                "CLIPFLOW_GOOGLE_CLIENT_ID": "",
                "CLIPFLOW_GOOGLE_CLIENT_SECRET": "",
            },
            clear=False,
        ):
            status = self.api.get(DIST_BASE + "credentials-status").json()
            self.assertFalse(status["live_publishing_enabled"])
            self.assertFalse(status["openai_configured"])
            self.assertEqual(status["tiktok_mode"], "manual_export_only")

        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=self.video.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity="sha256:" + "b" * 64,
                niche="founder-interviews",
                status="registered",
                detail="Seeded upload",
            )
        )
        self.db.commit()

        ranking = self.api.get(SRC_BASE + "niche-ranking").json()
        self.assertEqual(len(ranking["niches"]), 1)
        self.assertEqual(ranking["niches"][0]["niche"], "founder-interviews")
        self.assertEqual(ranking["niches"][0]["evidence_status"], "sources_only")
        self.assertIsNone(ranking["niches"][0]["avg_views"])

    def test_complete_v1_loop_from_connection_to_delivery_metrics_refill_and_cleanup(self):
        now = datetime.now(timezone.utc)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        storage = root / "storage"
        for sub in ("uploads", "audio", "processing_results"):
            (storage / sub).mkdir(parents=True, exist_ok=True)

        # Ensure clip file exists inside temp root for media validation
        clip = self.clips[0]
        clip.review_status = "approved"
        clip_file = root / clip.clip_path
        clip_file.parent.mkdir(parents=True, exist_ok=True)
        clip_file.write_bytes(b"rendered-demo-mp4-bytes")
        clip.file_size_bytes = clip_file.stat().st_size

        # Seed rights and niche on the video
        self.db.add(
            ContentRightsEvidenceRecord(
                workspace_id=self.workspace_id,
                video_id=self.video.id,
                basis="owned",
                evidence_reference="Owner-created media",
                verified_by="Owner",
                editing_allowed=True,
                redistribution_allowed=True,
                commercial_use_allowed=True,
                verified_at=now - timedelta(days=1),
                created_at=now - timedelta(days=1),
            )
        )
        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=self.video.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity="sha256:" + "c" * 64,
                niche="ai-engineering",
                status="registered",
                detail="Seeded source",
            )
        )
        self.db.commit()

        # 1. Seed a due unverified plan for X and verify TikTok connection is blocked
        dest_x, handoff, plan_x = seed_verified_plan(
            self.db,
            self.workspace_id,
            clip.id,
            platform="X",
            handle="clipflow_x",
            planned_at=now - timedelta(minutes=10),
            verified=False,
        )
        dest_tt = Destination(
            workspace_id=self.workspace_id,
            platform="TikTok",
            handle="clipflow_tt",
            timezone_name="UTC",
            daily_limit=5,
            spacing_minutes=60,
        )
        self.db.add(dest_tt)
        self.db.commit()

        with self.assertRaises(DeliveryBlocked):
            connect_destination(self.db, dest_tt, external_account_id="tt_1", access_token="x", store=self.store)

        # 2. Connect X account (token goes to Keychain store, never SQLite)
        def handle_x(r):
            if r.url.host == "upload.x.com":
                if b"command=INIT" in r.content:
                    return httpx.Response(202, json={"media_id_string": "777"})
                if b"command=FINALIZE" in r.content:
                    return httpx.Response(200, json={"media_id_string": "777"})
                return httpx.Response(204)
            if r.method == "POST" and r.url.path == "/2/tweets":
                return httpx.Response(201, json={"data": {"id": "999888777"}})
            if r.method == "GET" and r.url.path == "/2/tweets/999888777":
                return httpx.Response(200, json={"data": {
                    "id": "999888777",
                    "author_id": "555111",
                    "public_metrics": {
                        "impression_count": 4800,
                        "like_count": 320,
                        "reply_count": 18,
                        "retweet_count": 44,
                    },
                }})
            return httpx.Response(404)

        http = self.enterContext(httpx.Client(transport=httpx.MockTransport(handle_x)))
        conn = connect_destination(
            self.db, dest_x, external_account_id="555111", access_token="secret-x-token", http=http, store=self.store
        )
        self.db.commit()
        self.assertEqual(conn.status, "connected")
        self.assertNotIn("secret-x-token", str(conn.credential_ref or ""))

        from isolated_data import seed_panel
        seed_panel(self.db,self.workspace_id,clip,clip_file,"X")
        self.db.commit()
        # 3. Live dispatch is blocked while CLIPFLOW_LIVE_PUBLISHING_ENABLED=0
        with patch.dict(os.environ, {"CLIPFLOW_LIVE_PUBLISHING_ENABLED": "0"}):
            with self.assertRaises(DeliveryBlocked):
                dispatch_plan(self.factory, self.workspace_id, plan_x.id, http=http, store=self.store)

        # 4. Delivery worker dry-run sees the due plan without dispatching
        with patch.dict(os.environ, {"CLIPFLOW_LIVE_PUBLISHING_ENABLED": "1"}):
            dry_cycle = run_delivery_cycle(self.factory, self.workspace_id, execute=False, now=now)
            self.assertEqual(dry_cycle["due_plans"], [])
            self.assertEqual(run_delivery_cycle(self.factory, self.workspace_id, execute=True,
                now=now, http=http, store=self.store)["dispatched"], [])
            self.db.expire_all()
            with self.assertRaises(DeliveryBlocked):
                dispatch_plan(self.factory, self.workspace_id, plan_x.id, http=http, store=self.store)
            self.assertEqual(dry_cycle["dispatched"], [])

            # Execute dispatch -> accepted -> reconcile -> verified!
            with patch("app.services.provider_registry.validate_handoff", return_value=clip_file), \
                 patch("app.api.distribution.validate_handoff", return_value=clip_file):
                root_url = DIST_BASE + "plans/" + plan_x.id + "/"
                view = self.api.get(DIST_BASE.rstrip("/")).json()["plans"][0]
                self.assertEqual(view["delivery_mode"], "manual")
                change = dict(expected_updated_at=view["updated_at"], reason="Checked fixture destination",
                              state="confirmed_unpublished")
                checked = self.api.post(root_url+"decisions",json=change)
                self.assertEqual(checked.status_code, 200, checked.text)
                self.assertEqual(self.api.post(root_url+"decisions", json=change).status_code,409)
                change.update(expected_updated_at=checked.json()["updated_at"], state="automatic",
                              confirm_automatic=True, fingerprint="stale")
                self.assertEqual(self.api.post(root_url+"decisions",json=change).status_code,409)
                inspected = self.api.post(root_url+"approval-preview", json={})
                self.assertEqual(inspected.status_code,200,inspected.text)
                change["fingerprint"] = inspected.json()["fingerprint"]
                grant = self.api.post(root_url+"decisions",json=change)
                self.assertEqual(grant.status_code,200,grant.text)
                with self.assertRaises(DeliveryBlocked):
                    dispatch_plan(self.factory, self.workspace_id, plan_x.id, expected_decision_id=9999,
                                  http=http, store=self.store)
                exec_cycle = run_delivery_cycle(
                    self.factory, self.workspace_id, execute=True, now=now, http=http, store=self.store
                )
                self.assertEqual(len(exec_cycle["dispatched"]), 1)
                self.assertEqual(exec_cycle["dispatched"][0]["state"], "accepted")

                rec_cycle = run_delivery_cycle(
                    self.factory, self.workspace_id, execute=True, now=now, http=http, store=self.store
                )
                self.assertEqual(len(rec_cycle["reconciled"]), 1)
                self.assertEqual(rec_cycle["reconciled"][0]["state"], "verified")

        # 5. Sync live provider metrics into metric_snapshots -> feeds Analytics & Niche Ranking
        self.db.expire_all()
        snap = sync_plan_metrics(self.db, self.workspace_id, plan_x.id, http=http, store=self.store)
        self.db.commit()
        self.assertEqual(snap["views"], 4800)
        self.assertEqual(snap["likes"], 320)
        self.assertIsNone(snap["retention_pct"])

        ranking = self.api.get(SRC_BASE + "niche-ranking").json()
        self.assertEqual(ranking["niches"][0]["niche"], "ai-engineering")
        self.assertEqual(ranking["niches"][0]["evidence_status"], "verified_metrics")
        self.assertEqual(ranking["niches"][0]["avg_views"], 4800.0)

        # 6. Idle replenishment enqueues a new authorized upload in the proven niche
        next_file = storage / "uploads" / "next_source.mp4"
        next_file.write_bytes(b"fresh-authorized-source")
        v2 = Video(
            workspace_id=self.workspace_id,
            original_filename="next_source.mp4",
            stored_filename="next_source.mp4",
            file_size_bytes=next_file.stat().st_size,
        )
        self.db.add(v2)
        self.db.flush()
        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=v2.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity="sha256:" + hashlib.sha256(b"fresh-authorized-source").hexdigest(),
                niche="ai-engineering",
                status="registered",
                detail="Fresh upload",
            )
        )
        self.db.add(
            ContentRightsEvidenceRecord(
                workspace_id=self.workspace_id,
                video_id=v2.id,
                basis="owned",
                evidence_reference="Owner fresh upload",
                verified_by="Owner",
                editing_allowed=True,
                redistribution_allowed=True,
                commercial_use_allowed=True,
                verified_at=now - timedelta(hours=1),
                created_at=now - timedelta(hours=1),
            )
        )
        self.db.add(
            LifecycleSettings(
                workspace_id=self.workspace_id,
                idle_hours=24,
                original_days=90,
                clip_days=90,
                audio_days=7,
                last_activity=now - timedelta(hours=26),
            )
        )
        self.db.commit()

        refill = run_replenishment(
            self.db, self.workspace_id, dry_run=False, now=now, upload_dir=storage / "uploads"
        )
        self.db.commit()
        self.assertEqual(refill["run"]["status"], "enqueued")
        self.assertEqual(refill["run"]["selected_video_id"], v2.id)

        # 7. Disconnect cleanly removes Keychain credential
        disconnected = disconnect_destination(self.db, dest_x, http=http, store=self.store)
        self.db.commit()
        self.assertEqual(disconnected.status, "disconnected")
        self.assertIsNone(self.store.rows.get(f"{self.workspace_id}/{dest_x.id}"))

        # 8. Retention cleanup removes expired intermediate audio after job completion with tombstone
        audio_file = storage / "audio" / f"{self.video.id}.wav"
        audio_file.write_bytes(b"wav-bytes")
        job1 = self.db.scalar(select(ProcessingJob).where(ProcessingJob.video_id == self.video.id))
        job1.finished_at = now - timedelta(days=15)
        self.clips[1].review_status = "approved"
        self.db.commit()

        cleanup = execute_cleanup(
            self.db, self.workspace_id, dry_run=False, now=now, storage_dir=storage, backend_dir=root
        )
        self.db.commit()
        self.assertEqual(cleanup["deleted_count"], 1)
        self.assertFalse(audio_file.exists())
        self.assertEqual(cleanup["events"][0]["artifact_type"], "intermediate_audio")
        self.assertEqual(cleanup["events"][0]["status"], "deleted")
