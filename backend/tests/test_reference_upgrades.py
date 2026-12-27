"""Comprehensive tests for upgrades inspired by yt-dlp, ClipsAI, and Postiz."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import cv2
from fastapi import HTTPException
import httpx

from app.services import (
    caption_service,
    clip_renderer,
    moment_detection,
    platform_preflight,
    text_tiling,
    video_service,
    youtube_import,
)
from app.services.meta_delivery import MetaAccount, MetaAdapter, MetaBinding, MetaUpload
from app.services.provider_errors import canonical_release_url, classify_provider_error
from app.services.x_delivery import XAccount, XAdapter, XBinding, XUpload
from test_analytics_feedback import seed_verified_plan
import test_operator
from test_youtube_delivery import Store


class YtDlpResilienceTests(unittest.TestCase):
    def test_classify_ytdlp_errors(self):
        self.assertEqual(
            youtube_import.classify_ytdlp_error("ERROR: Private video. Sign in if you've been granted access")[0],
            "private_or_unavailable",
        )
        self.assertEqual(
            youtube_import.classify_ytdlp_error("ERROR: This live event will begin in 2 hours")[0],
            "live_stream",
        )
        self.assertEqual(
            youtube_import.classify_ytdlp_error("ERROR: Uploader has not made this video available in your country")[0],
            "geo_restricted",
        )
        self.assertEqual(
            youtube_import.classify_ytdlp_error("File is larger than max-filesize (2147483648 bytes)")[0],
            "file_too_large",
        )
        self.assertEqual(
            youtube_import.classify_ytdlp_error("ERROR: unable to download video data: HTTP Error 403: Forbidden")[0],
            "rate_limited_or_403",
        )

    def test_player_client_fallback_recovers_after_403(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(list(args))
            if len(calls) == 1:
                raise subprocess.CalledProcessError(
                    1, args, stderr=b"ERROR: HTTP Error 403: Forbidden (SABR)"
                )
            out_path = Path(args[args.index("-o") + 1])
            out_path.write_bytes(b"mp4-bytes")
            return subprocess.CompletedProcess(args, 0)

        with patch.object(video_service, "BACKEND_DIR", root), patch.object(
            youtube_import.subprocess, "run", side_effect=fake_run
        ):
            youtube_import.record_approval("dQw4w9WgXcQ")
            work = root / "work"
            work.mkdir()
            result = youtube_import.fetch_approved("dQw4w9WgXcQ", work)
            self.assertTrue(result.is_file())
            self.assertEqual(len(calls), 2)
            self.assertIn("-S", calls[0])
            self.assertNotIn("--extractor-args", calls[0])
            self.assertIn("--extractor-args", calls[1])
            self.assertIn("web_safari", calls[1][calls[1].index("--extractor-args") + 1])

    def test_terminal_error_does_not_retry_fallback_clients(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        calls = []

        def fake_run(args, **kwargs):
            calls.append(list(args))
            raise subprocess.CalledProcessError(1, args, stderr=b"ERROR: Private video.")

        with patch.object(video_service, "BACKEND_DIR", root), patch.object(
            youtube_import.subprocess, "run", side_effect=fake_run
        ):
            youtube_import.record_approval("dQw4w9WgXcQ")
            work = root / "work"
            work.mkdir()
            with self.assertRaises(HTTPException) as ctx:
                youtube_import.fetch_approved("dQw4w9WgXcQ", work)
            self.assertEqual(ctx.exception.status_code, 422)
            self.assertIn("private", ctx.exception.detail.lower())
            self.assertEqual(len(calls), 1)

    def test_heatmap_chapters_and_signals_persistence(self):
        peaks = youtube_import.extract_heatmap_peaks([
            {"start_time": 10.0, "end_time": 15.0, "value": 0.3},
            {"start_time": 40.0, "end_time": 45.0, "value": 0.82},
            {"start_time": 45.0, "end_time": 52.0, "value": 0.96},
            {"start_time": 120.0, "end_time": 130.0, "value": 0.75},
        ])
        self.assertEqual(len(peaks), 2)
        self.assertEqual(peaks[0]["start_time"], 40.0)
        self.assertEqual(peaks[0]["end_time"], 52.0)
        self.assertAlmostEqual(peaks[0]["intensity"], 0.96)

        chapters = youtube_import.extract_chapters([
            {"title": "Intro", "start_time": 0, "end_time": 30},
            {"title": "Main Debate", "start_time": 30, "end_time": 150},
        ])
        self.assertEqual(len(chapters), 2)

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(video_service, "BACKEND_DIR", root):
            vid = str(uuid4())
            saved = youtube_import.save_video_signals(vid, {
                "title": "Podcast Ep 1",
                "chapters": chapters,
                "heatmap_peaks": peaks,
                "tags": ["podcast", "debate"],
            })
            self.assertIsNotNone(saved)
            loaded = youtube_import.load_video_signals(vid)
            self.assertEqual(len(loaded["chapters"]), 2)
            self.assertEqual(len(loaded["heatmap_peaks"]), 2)


class ClipsAiSegmentationAndReframingTests(unittest.TestCase):
    def _two_topic_segments(self) -> list[dict]:
        football = [
            "Arsenal dominated midfield possession during the Premier League derby match.",
            "The striker scored a curling volley past the goalkeeper from twenty yards.",
            "Tactical pressing forced defenders into errors across the second half.",
            "Manager substitutions unlocked wingers attacking the penalty box.",
            "Championship title race points tightened after that late stoppage time goal.",
            "Stadium supporters erupted as the referee blew the final whistle.",
        ]
        startups = [
            "Now switching gears to venture capital fundraising and enterprise SaaS pricing.",
            "Founders should measure net dollar retention and payback period before hiring sales.",
            "Annual recurring revenue compounds fastest when onboarding friction disappears.",
            "Seed investors scrutinize gross margins, churn cohorts, and customer acquisition cost.",
            "Bootstrapped software companies often outlast overfunded competitors during downturns.",
            "Focus your engineering roadmap on retention features customers renew every quarter.",
        ]
        segs = []
        t = 0.0
        for idx, line in enumerate(football + startups):
            if idx == len(football):
                t += 2.5  # natural topic pause
            segs.append({"start": round(t, 2), "end": round(t + 6.0, 2), "text": line})
            t += 6.2
        return segs

    def test_text_tiling_finds_topic_shift_and_chunks_long_transcript(self):
        segs = self._two_topic_segments()
        boundaries = text_tiling.find_topic_boundaries(segs)
        self.assertTrue(any(4 <= b <= 8 for b in boundaries), f"Expected shift near index 6, got {boundaries}")

        # Pure lexical topic shift (zero pauses): repeated topic terms drop to 0 across boundary
        lexical_segs = [
            {"start": i * 5.0, "end": i * 5.0 + 4.9, "text": (
                "Premier League football striker goal midfield goalkeeper match."
                if i < 6 else
                "Venture capital SaaS startup founders revenue retention churn."
            )}
            for i in range(12)
        ]
        lex_boundaries = text_tiling.find_topic_boundaries(lexical_segs)
        self.assertIn(6, lex_boundaries, f"Expected pure lexical TextTiling cut at 6, got {lex_boundaries}")

        # Long transcript chunking splits cleanly without losing segments
        chunks = text_tiling.chunk_long_transcript(segs, max_chars=450)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0][0]["text"], segs[0]["text"])
        self.assertEqual(chunks[-1][-1]["text"], segs[-1]["text"])

        # Deterministic candidate generation produces valid duration-bounded candidates
        cands = text_tiling.generate_tiling_candidates(
            segs,
            video_duration=80.0,
            min_seconds=20,
            max_seconds=60,
            heatmap_peaks=[{"start_time": 40.0, "end_time": 60.0, "intensity": 0.95}],
        )
        self.assertGreaterEqual(len(cands), 1)
        for c in cands:
            dur = c["end"] - c["start"]
            self.assertGreaterEqual(dur, 20.0)
            self.assertLessEqual(dur, 60.0)
            self.assertTrue(45 <= c["engagement_score"] <= 92)

    def test_moment_detection_uses_signals_and_texttiling_fallback(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        transcript_dir = root / "transcripts"
        cand_dir = root / "candidates"
        transcript_dir.mkdir()
        cand_dir.mkdir()
        vid = str(uuid4())
        segs = self._two_topic_segments()
        (transcript_dir / f"{vid}.json").write_text(
            json.dumps({"duration_seconds": 80.0, "segments": segs}),
            encoding="utf-8",
        )
        captured_prompts: list[str] = []

        def fake_local_chat(messages, **kwargs):
            captured_prompts.append(messages[-1]["content"])
            # Simulate an LLM returning 0 candidates so TextTiling fallback engages.
            return {"content": json.dumps({"candidates": []})}

        with patch.object(video_service, "BACKEND_DIR", root), \
             patch.object(moment_detection, "TRANSCRIPT_DIR", transcript_dir), \
             patch.object(moment_detection, "CANDIDATE_DIR", cand_dir), \
             patch.object(moment_detection, "local_enabled", return_value=True), \
             patch.object(moment_detection, "local_json_chat", side_effect=fake_local_chat):
            youtube_import.save_video_signals(vid, {
                "title": "Sports & Startups",
                "chapters": [{"title": "SaaS Deep Dive", "start_time": 39.0, "end_time": 78.0}],
                "heatmap_peaks": [{"start_time": 42.0, "end_time": 58.0, "intensity": 0.91}],
            })
            result = moment_detection.detect_moments(vid)
            self.assertIn("Most-Replayed", captured_prompts[0])
            self.assertIn("SaaS Deep Dive", captured_prompts[0])
            self.assertEqual(result["segmentation_source"], "text_tiling_fallback")
            self.assertGreaterEqual(result["candidate_count"], 1)
            self.assertEqual(result["signals_used"]["chapters"], 1)
            self.assertEqual(result["signals_used"]["heatmap_peaks"], 1)

    def test_dynamic_scene_cut_detection_and_multi_shot_smart_crop_render(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        words = root / "words"
        uploads = root / "uploads"
        words.mkdir()
        uploads.mkdir()
        vid = str(uuid4())
        cid = f"{vid}_1"
        src = uploads / f"{vid}.mp4"

        # Synthesize a 4-second 320x180 video with a hard scene cut at t=2.0s (blue -> red).
        ffmpeg = clip_renderer.get_ffmpeg_binary()
        subprocess.run(
            [
                ffmpeg, "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=blue:size=320x180:rate=10:duration=2",
                "-f", "lavfi", "-i", "color=c=red:size=320x180:rate=10:duration=2",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src),
            ],
            check=True,
        )

        cuts = clip_renderer.detect_scene_cuts(src, 0.0, 4.0)
        self.assertEqual(len(cuts), 1, f"Expected 1 scene cut around 2.0s, got {cuts}")
        self.assertAlmostEqual(cuts[0], 2.0, delta=0.6)

        # Verify merging of near-identical segments and dynamic crop expression syntax
        merged = clip_renderer.merge_similar_crop_segments([
            {"start": 0.0, "end": 1.0, "center_x": 0.25},
            {"start": 1.0, "end": 2.0, "center_x": 0.27},
            {"start": 2.0, "end": 4.0, "center_x": 0.78},
        ])
        self.assertEqual(len(merged), 2)
        expr = clip_renderer.build_dynamic_crop_x_expression(merged)
        self.assertIn("if(lt(t,2.000),0.2500,0.7800)", expr)

        # Render full multi-shot clip using FFmpeg with dynamic smart_crop centers (0.20 then 0.80)
        (root / f"{vid}.json").write_text(json.dumps({
            "video_duration_seconds": 4.0,
            "candidates": [{"candidate_id": cid, "title": "Two Shot", "start": 0.0, "end": 4.0}],
        }))
        (words / f"{vid}.json").write_text(json.dumps({
            "words": [{"text": "Cut", "start": 0.5, "end": 3.5}],
        }))
        shot_centers = iter([0.20, 0.80])
        with patch.multiple(clip_renderer, UPLOAD_DIR=uploads, CANDIDATE_DIR=root, CLIP_DIR=root), \
             patch.multiple(caption_service, TRANSCRIPT_DIR=words, CANDIDATE_DIR=root, CAPTION_DIR=root), \
             patch.object(clip_renderer, "workspace_watermark", return_value=None), \
             patch.object(clip_renderer, "detect_speaker_center_ratio", side_effect=lambda *a, **k: next(shot_centers, 0.5)):
            out = clip_renderer.render_clip(vid, cid, framing_mode="smart_crop", normalize_audio=False)
            self.assertEqual(out["framing_mode"], "smart_crop")
            cap = cv2.VideoCapture(out["clip_path"])
            try:
                ok, frame = cap.read()
                self.assertTrue(ok)
                self.assertEqual(frame.shape[:2], (1280, 720))
            finally:
                cap.release()


class PostizResilienceTests(unittest.TestCase):
    def test_provider_error_classification_and_release_urls(self):
        yt_quota = classify_provider_error("YouTube Shorts", 403, '{"error":{"errors":[{"reason":"quotaExceeded"}]}}')
        self.assertEqual((yt_quota.outcome, yt_quota.category), ("throttled", "rate_limited"))

        ig_size = classify_provider_error("Instagram Reels", 400, '{"error":{"error_subcode":2207053}}')
        self.assertEqual((ig_size.outcome, ig_size.category), ("rejected", "bad_body"))

        ig_revoked = classify_provider_error("Instagram Reels", 400, '{"error":"REVOKED_ACCESS_TOKEN"}')
        self.assertEqual((ig_revoked.outcome, ig_revoked.category), ("expired", "refresh_token"))

        th_wait = classify_provider_error("Threads", 400, '{"error":{"code":4279009}}')
        self.assertEqual((th_wait.outcome, th_wait.category), ("throttled", "transient"))

        x_dup = classify_provider_error("X", 403, '{"detail":"duplicate-rules violation"}')
        self.assertEqual((x_dup.outcome, x_dup.category), ("rejected", "bad_body"))

        self.assertEqual(
            canonical_release_url("YouTube Shorts", "abc123XYZ_-", "@creator"),
            "https://www.youtube.com/shorts/abc123XYZ_-",
        )
        self.assertEqual(
            canonical_release_url("X", "1888888888", "@owner"),
            "https://x.com/owner/status/1888888888",
        )
        self.assertEqual(
            canonical_release_url("Facebook Reels", "fb_vid_789"),
            "https://www.facebook.com/reel/fb_vid_789",
        )
        # Unsafe remote_id is rejected
        self.assertIsNone(canonical_release_url("YouTube Shorts", "../../evil?x=1"))

    def test_meta_container_polling_recovers_from_in_progress(self):
        store = Store()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip.mp4"
        path.write_bytes(b"meta-poll-bytes")
        digest = hashlib.sha256(b"meta-poll-bytes").hexdigest()
        state = {"publish_attempts": 0, "status_polls": 0}

        def handler(r: httpx.Request) -> httpx.Response:
            if r.url.path.endswith("/media"):
                return httpx.Response(200, json={"id": "cont_999"})
            if r.url.path.endswith("/media_publish"):
                state["publish_attempts"] += 1
                if state["publish_attempts"] == 1:
                    return httpx.Response(400, json={"error": {"code": 9007, "error_subcode": 2207027, "message": "Media ID is not available"}})
                return httpx.Response(200, json={"id": "ig_post_ready"})
            if r.url.path.endswith("/cont_999"):
                state["status_polls"] += 1
                if state["status_polls"] == 1:
                    return httpx.Response(200, json={"id": "cont_999", "status_code": "IN_PROGRESS"})
                return httpx.Response(200, json={"id": "cont_999", "status_code": "FINISHED"})
            return httpx.Response(404)

        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))
        acc = MetaAccount(MetaBinding("ws", "dest", "Instagram Reels", "178414000001", "creator"), client, store)
        acc.save_token("tok")
        adapter = MetaAdapter(acc, MetaUpload("p1", "h1", path, digest, "Cap", "https://cdn.example.com/clip.mp4"))

        with patch.dict(os.environ, CLIPFLOW_META_POLL_SECONDS="0"):
            receipt = adapter.submit("p1", "dest", "h1")
        self.assertEqual((receipt.outcome, receipt.remote_id), ("accepted", "ig_post_ready"))
        self.assertEqual(state["publish_attempts"], 2)
        self.assertEqual(state["status_polls"], 2)

    def test_x_multi_poll_processing_and_preflight_caption_limits(self):
        store = Store()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip.mp4"
        path.write_bytes(b"x-poll-bytes")
        digest = hashlib.sha256(b"x-poll-bytes").hexdigest()
        polls = {"count": 0}

        def handler(r: httpx.Request) -> httpx.Response:
            if r.url.host == "upload.x.com":
                if r.method == "GET":
                    polls["count"] += 1
                    st = "in_progress" if polls["count"] == 1 else "succeeded"
                    return httpx.Response(200, json={"processing_info": {"state": st, "check_after_secs": 1}})
                if b"command=INIT" in r.content:
                    return httpx.Response(202, json={"media_id_string": "7777"})
                if b"command=FINALIZE" in r.content:
                    return httpx.Response(200, json={"media_id_string": "7777", "processing_info": {"state": "pending", "check_after_secs": 1}})
                return httpx.Response(204)
            if r.method == "POST" and r.url.path == "/2/tweets":
                return httpx.Response(201, json={"data": {"id": "1999999999"}})
            return httpx.Response(404)

        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(handler)))
        acc = XAccount(XBinding("ws", "dest_x", "424242", "owner"), client, store)
        acc.save_token("tok")
        adapter = XAdapter(acc, XUpload("p1", "h1", path, digest, "Short post"))
        with patch.dict(os.environ, CLIPFLOW_X_POLL_MAX_SECONDS="0"):
            res = adapter.submit("p1", "dest_x", "h1")
        self.assertEqual((res.outcome, res.remote_id), ("accepted", "1999999999"))
        self.assertEqual(polls["count"], 2)

        # Preflight caption limits across X, Threads, Instagram
        good_media = dict(
            duration=30.0, size=5_000_000, width=720, height=1280, fps=30.0,
            video="h264", audio="aac", sample_rate=48000, square_pixels=True,
            video_bps=2_000_000, audio_bps=128000,
        )
        self.assertFalse(platform_preflight.evaluate_platform("X", good_media, description="x" * 281)["all_passed"])
        self.assertFalse(platform_preflight.evaluate_platform("Threads", good_media, description="t" * 501)["all_passed"])
        self.assertFalse(platform_preflight.evaluate_platform("Instagram Reels", good_media, description="i" * 2201)["all_passed"])


class DistributionReleaseUrlApiTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)

    def test_calendar_and_events_expose_release_url(self):
        from sqlalchemy import select
        from app.models import ClipAsset, Video

        video = self.db.get(Video, self.video_id)
        clip = self.db.scalars(select(ClipAsset)).first()
        _dest, _handoff, plan = seed_verified_plan(
            self.db,
            video.workspace_id,
            clip.id,
            planned_at=datetime.now(timezone.utc) - timedelta(hours=1),
            remote_id="dQw4w9WgXcQ",
        )
        cal = self.api.get("http://testserver/api/v1/distribution").json()
        p = next(item for item in cal["plans"] if item["id"] == plan.id)
        self.assertEqual(
            p["latest_delivery"]["release_url"],
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        )
        events = self.api.get(f"http://testserver/api/v1/distribution/plans/{plan.id}/events").json()
        verified_ev = next(ev for ev in events["events"] if ev["state"] == "verified")
        self.assertEqual(
            verified_ev["release_url"],
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        )
