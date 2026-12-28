from datetime import datetime, timedelta, timezone
import unittest
from uuid import uuid4

from sqlalchemy import select

import test_operator
from test_analytics_feedback import seed_verified_plan
from test_youtube_delivery import Store, CHANNEL
from app.models import ClipAsset, Video
from app.services.platform_preflight import evaluate_platform
from app.services.youtube_auth import Account, Binding, SCOPES

DIST_BASE = "http://testserver/api/v1/distribution/"


class ProviderCapabilitiesAndPreflightTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()

    def test_capabilities_cover_all_six_v1_platforms(self):
        res = self.api.get(DIST_BASE + "capabilities")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertFalse(body["publishing_authorized"])
        names = {p["platform"] for p in body["platforms"]}
        self.assertEqual(
            names,
            {"TikTok", "Instagram Reels", "Facebook Reels", "YouTube Shorts", "X", "Threads"},
        )
        tiktok = next(p for p in body["platforms"] if p["platform"] == "TikTok")
        self.assertEqual(tiktok["delivery_mode"], "manual_export_only")
        self.assertFalse(tiktok["automatic_dispatch_enabled"])
        threads = next(p for p in body["platforms"] if p["platform"] == "Threads")
        self.assertTrue(threads["requires_public_media_url"])

    def test_universal_preflight_evaluates_all_six_platforms(self):
        good_media = dict(
            duration=42.0,
            size=12_000_000,
            width=720,
            height=1280,
            fps=30.0,
            video="h264",
            audio="aac",
            sample_rate=48000,
            square_pixels=True,
            video_bps=2_200_000,
            audio_bps=128000,
        )
        for platform in ("YouTube Shorts", "Instagram Reels", "Facebook Reels", "TikTok", "X", "Threads"):
            result = evaluate_platform(platform, good_media, title="Strong Hook", description="Details")
            self.assertEqual(result["platform"], platform)
            self.assertTrue(all(result["checks"].values()), f"Failed {platform}: {result['checks']}")
            self.assertFalse(result["publishing_authorized"])

        # Bad duration & title for YouTube Shorts and X
        long_media = {**good_media, "duration": 200.0}
        yt_bad = evaluate_platform("YouTube Shorts", long_media, title="Bad <title>", description="Ok")
        self.assertFalse(yt_bad["all_passed"])
        self.assertFalse(yt_bad["checks"]["Duration <= 180 seconds"])
        self.assertFalse(yt_bad["checks"]["Title 1–100 chars without <>"])

        x_bad = evaluate_platform("X", long_media)
        self.assertFalse(x_bad["all_passed"])
        self.assertFalse(x_bad["checks"]["Duration <= 140 seconds"])

    def test_brand_handle_and_delivery_event_timeline(self):
        dest, _, plan = seed_verified_plan(
            self.db,
            self.workspace_id,
            self.clips[0].id,
            planned_at=datetime.now(timezone.utc) - timedelta(hours=1),
            remote_id="yt_timeline_1",
        )
        r_brand = self.api.put(
            DIST_BASE + f"destinations/{dest.id}/brand",
            json={"brand_handle": "@ClipFlowBrand"},
        )
        self.assertEqual(r_brand.status_code, 200, r_brand.text)
        self.assertEqual(r_brand.json()["brand_handle"], "@ClipFlowBrand")

        # Invalid brand handle rejected
        self.assertEqual(
            self.api.put(
                DIST_BASE + f"destinations/{dest.id}/brand",
                json={"brand_handle": "<script>"},
            ).status_code,
            422,
        )

        cal = self.api.get(DIST_BASE).json()
        d = next(item for item in cal["destinations"] if item["id"] == dest.id)
        self.assertEqual(d["connection"]["brand_handle"], "@ClipFlowBrand")
        self.assertFalse(d["connected"])
        p = next(item for item in cal["plans"] if item["id"] == plan.id)
        self.assertEqual(p["latest_delivery"]["state"], "verified")
        self.assertEqual(p["latest_delivery"]["remote_id"], "yt_timeline_1")

        events = self.api.get(DIST_BASE + f"plans/{plan.id}/events").json()
        self.assertEqual([e["state"] for e in events["events"]], ["submitting", "verified"])
        self.assertEqual(self.api.get(DIST_BASE + f"plans/{uuid4()}/events").status_code, 404)

    def test_operational_health_reports_live_counts_and_schema(self):
        res = self.api.get("http://testserver/api/v1/operations/health")
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["status"], "degraded")
        self.assertIn("processing", data["worker_issues"])
        self.assertEqual(data["schema_revision"], "0023")
        self.assertFalse(data["autopilot_enabled"])
        self.assertFalse(data["deletion_enabled"])
        self.assertFalse(data["publishing_authorized"])
        self.assertEqual(data["connected_destinations"], 0)

    def test_youtube_cleanup_revoked_clears_local_grant_and_sessions(self):
        import os
        from unittest.mock import patch
        import httpx

        store = Store()
        with patch.dict(os.environ, CLIPFLOW_GOOGLE_CLIENT_ID="cid", CLIPFLOW_GOOGLE_CLIENT_SECRET="sec"):
            http = self.enterContext(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
            acc = Account(Binding("ws", "dest", CHANNEL, "example"), http, store)
            acc.save("revoked-token")
            store.set_password("ClipFlow.YouTube.v1", acc.binding.key + "/session/plan-1", "{}")
            self.assertTrue(acc.cleanup_revoked(["plan-1"]))
            self.assertEqual(store.rows, {})
            self.assertFalse(acc.cleanup_revoked(["plan-1"]))
