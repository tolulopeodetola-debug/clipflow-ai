"""Tests for renderer framing/loudnorm, caption editing, worker heartbeats/supervisor, R2/S3 staging, transcription provider, and score calibration."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import cv2
import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import test_operator
from test_analytics_feedback import seed_verified_plan
from app.models import Candidate, ClipAsset, ClipScore, ProcessingJob, Video
from app.services import caption_editor_service, caption_service, clip_renderer, transcription_service
from app.services.analytics_feedback import record_snapshot, score_calibration
from app.services.media_hosting import MediaHostingError, presigned_get_url, stage_clip_media
from app.services.worker_health import acknowledge_alert, emit_alert, list_worker_health, record_heartbeat
from app.workers.supervisor import run_supervised_pass

OPS_BASE = "http://testserver/api/v1/operations/"
CLIPS_BASE = "http://testserver/api/v1/clips/"


class RobustnessUpgradeTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()
        self.factory = sessionmaker(bind=self.db.get_bind())

    def test_managed_slots_back_off_and_recover(self):
        from app.services.worker_manager import child_environment
        from app.workers.processing_worker import slot_limit
        healthy = dict(disk_free=10*1024**3, cpu_count=4, load_one_minute=2, memory_used_pct=55)
        with patch.dict(os.environ, child_environment()), patch("app.services.worker_manager.host_resources") as probe:
            for change, expected in [({"disk_free": 1024**3},0), ({"memory_used_pct":92},1),
                                     ({"load_one_minute":6},1), ({"disk_free":4*1024**3},1), ({},4)]:
                probe.return_value = dict(healthy, **change)
                self.assertEqual(slot_limit(4), expected)

    def test_global_dry_run_overrides_live_switch(self):
        from app.services.provider_registry import live_publishing_enabled
        with patch.dict(os.environ, GLOBAL_DRY_RUN="true", CLIPFLOW_LIVE_PUBLISHING_ENABLED="1"):
            self.assertFalse(live_publishing_enabled())

    def test_blur_fill_smart_crop_fallback_and_loudnorm_render(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        words = root / "words"
        uploads = root / "uploads"
        words.mkdir()
        uploads.mkdir()
        self.enterContext(
            patch.multiple(clip_renderer, UPLOAD_DIR=uploads, CANDIDATE_DIR=root, CLIP_DIR=root)
        )
        self.enterContext(
            patch.multiple(caption_service, TRANSCRIPT_DIR=words, CANDIDATE_DIR=root, CAPTION_DIR=root)
        )

        vid = str(uuid4())
        cid = f"{vid}_1"
        src = uploads / f"{vid}.mp4"
        subprocess.run(
            [
                clip_renderer.get_ffmpeg_binary(),
                "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=3",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
                str(src),
            ],
            check=True,
            timeout=60,
        )
        (root / f"{vid}.json").write_text(
            json.dumps({"video_duration_seconds": 3.0, "candidates": [{"candidate_id": cid, "title": "Blur Test", "start": 0, "end": 3}]})
        )
        (words / f"{vid}.json").write_text(
            json.dumps({"words": [{"text": "Hello", "start": 0.2, "end": 1.0}, {"text": "world", "start": 1.1, "end": 2.0}]})
        )

        with patch.object(clip_renderer, "workspace_watermark", return_value="@Demo"):
            out = clip_renderer.render_clip(vid, cid, framing_mode="blur_fill", normalize_audio=True)

        self.assertEqual(out["framing_mode"], "blur_fill")
        self.assertTrue(out["audio_normalized"])
        cap = cv2.VideoCapture(out["clip_path"])
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, 1000)
            ok, frame = cap.read()
        finally:
            cap.release()
        self.assertTrue(ok)
        self.assertEqual(frame.shape[:2], (1280, 720))
        # Blur fill eliminates pure black bars in the top/bottom backdrop
        self.assertGreater(float(frame[220:320, :, :].mean()), 10.0)

        # Smart crop with mocked face center crops cleanly to 720x1280
        with patch.object(clip_renderer, "workspace_watermark", return_value=None), \
             patch.object(clip_renderer, "detect_speaker_center_ratio", return_value=0.35):
            out_sc = clip_renderer.render_clip(vid, cid, framing_mode="smart_crop", normalize_audio=False)
        self.assertEqual(out_sc["framing_mode"], "smart_crop")
        self.assertTrue(Path(out_sc["clip_path"]).is_file())

    def test_forecast_requires_distinct_clips_and_earlier_measurements(self):
        from app.services.editorial_learning import forecast
        samples = [("Shorts","60s+",i*2,i*2+1,str(i),60) for i in range(8)]
        self.assertEqual(forecast(samples)[0]["error"], 0)
        self.assertFalse(forecast(samples[:-1]*2))
        self.assertFalse(forecast([(a,b,c,90,d,e) for a,b,c,_,d,e in samples]))
        self.assertFalse(forecast(samples[:5]+[("Other",*s[1:]) for s in samples[5:]]))

    def test_editorial_patterns_and_local_options(self):
        from app.services.editorial_learning import review_patterns
        from app.services.editorial_checks import hook_options
        from app.models import ReviewDecision
        from fastapi import HTTPException
        row = self.clips[0]
        self.db.add(ReviewDecision(clip_asset_id=row.id, decision="rejected", previous_status="pending_review",
            reviewer_type="human", reviewer_identifier="owner", reason="[Slow start] private note"))
        self.db.commit()
        self.assertFalse(review_patterns(self.db, self.workspace_id)[0]["active"])
        self.assertEqual(review_patterns(self.db, "unknown"), [])
        with patch("app.services.editorial_checks.local_json_chat") as mock:
            mock.return_value = {"content":'{"hooks":["First?","Second"]}'}
            self.assertEqual(hook_options(self.db, self.workspace_id, row.id)["hooks"][1], "Second")
            self.assertNotIn("private note",str(mock.call_args))
            mock.return_value = {"content":'{"hooks":["same","SAME"]}'}
            with self.assertRaises(HTTPException):
                hook_options(self.db, self.workspace_id, row.id)

    def test_role_calibration_requires_distinct_renders_and_variation(self):
        from app.services.analytics_feedback import _comparison
        samples = {n: [(10*n, 5*n)] * 4 for n in range(4)}
        self.assertEqual(_comparison(samples),dict(samples=4,correlation=None))
        samples[4] = [(40,20)]
        self.assertEqual(_comparison(samples),dict(samples=5,correlation=1.0))
        self.assertIsNone(_comparison({n:[(5,n)] for n in range(10)})["correlation"])

    def test_word_highlights_do_not_inflate_reading_speed(self):
        from app.services.editorial_checks import caption_check
        events = [dict(text="This is a short line", start="0:00:00.00",end="0:00:00.40"),
                  dict(text="This is a short line", start="0:00:00.40",end="0:00:01.00")]
        report = caption_check(events, 1)
        self.assertEqual((report["lines"],report["fast"]),(1,0))
        raw = r"{\c&H00FFFF&}Old{\c&HFFFFFF&}\Nline"
        self.assertEqual(caption_editor_service._rewrite_dialogue_text(raw,"New line"),raw.replace("Old","New"))

    def test_audio_hints_and_source_word_confidence(self):
        from types import SimpleNamespace
        import numpy as np
        samples = np.concatenate([np.zeros(8000),np.full(8000,500.),np.zeros(4000)])
        bars,gaps = caption_editor_service.audio_hints(samples)
        self.assertEqual(gaps,[dict(start=0,end=100)])
        self.assertEqual(len(bars),160)
        self.assertEqual(caption_editor_service.audio_hints(np.array([])),([],[]))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/"transcripts").mkdir()
        cut = SimpleNamespace(start_seconds=5,end_seconds=8)
        with patch.object(caption_editor_service,"STORAGE_DIR",root):
            self.assertIsNone(caption_editor_service.uncertain_words("test",cut))
            (root/"transcripts/test.json").write_text(json.dumps(dict(video_id="test",words=[
                dict(text="outside",start=4,probability=.1),dict(text="check",start=6.5,probability=.35),
                dict(text="fine",start=7,probability=.95)])))
            self.assertEqual(caption_editor_service.uncertain_words("test",cut),
                [dict(text="check",start=150,probability=.35)])

    def test_motion_is_smoothed_only_inside_a_shot(self):
        with patch.object(clip_renderer, "detect_scene_cuts", return_value=[6.0]), \
             patch.object(clip_renderer, "detect_speaker_center_ratio", side_effect=[.2,.55,.8]):
            path = clip_renderer.detect_dynamic_crop_segments(Path("video.mp4"), 0, 9)
        self.assertTrue(path[1]["pan"])
        self.assertFalse(path[2].get("pan"))
        self.assertIn("t-3.000", clip_renderer.build_dynamic_crop_x_expression(path))

    def test_caption_quick_edit_and_rerender_api(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        storage = root / "storage"
        uploads = storage / "uploads"
        assets = storage / "processing_results" / "job1" / "attempt_1" / "assets"
        uploads.mkdir(parents=True)
        assets.mkdir(parents=True)

        # Create real video + ASS file inside temp storage
        src = uploads / self.video.stored_filename
        subprocess.run(
            [
                clip_renderer.get_ffmpeg_binary(),
                "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=15",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=15",
                "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
                str(src),
            ],
            check=True,
            timeout=60,
        )
        clip = self.clips[0]
        cand = self.db.get(Candidate, clip.candidate_id)
        cand.start_seconds = 1.0
        cand.end_seconds = 13.0
        ass_file = assets / "clip0.ass"
        ass_file.write_text(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Default,Arial,44,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,180,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:04.00,Default,,0,0,0,,{\\an2}Misheard wurd here\n",
            encoding="utf-8",
        )
        mp4_file = assets / "clip0.mp4"
        mp4_file.write_bytes(b"old")
        clip.caption_path = str(ass_file.relative_to(root))
        clip.clip_path = str(mp4_file.relative_to(root))
        self.db.commit()

        with patch.multiple(
            caption_editor_service,
            BACKEND_DIR=root,
            STORAGE_DIR=storage.resolve(),
            UPLOAD_DIR=uploads,
        ), patch.object(caption_editor_service, "workspace_watermark", return_value=None):
            res_get = self.api.get(CLIPS_BASE + f"{clip.id}/captions")
            self.assertEqual(res_get.status_code, 200, res_get.text)
            self.assertEqual(res_get.json()["events"][0]["text"], "Misheard wurd here")

            review = CLIPS_BASE + f"{clip.id}/story-review"
            notes = dict(completeness=42, context="Setup", emotional_arc="Flat", payoff="None", suggestion="Trim.")
            with patch("app.services.editorial_checks.local_json_chat") as local:
                self.assertEqual(self.api.post(review, headers={"X-ClipFlow-Profile":"absent"}).status_code, 404)
                local.assert_not_called()
                local.return_value = {"content": json.dumps(notes)}
                self.assertEqual(self.api.post(review).json(), notes)
                local.return_value = {"content": json.dumps(dict(notes, completeness=101))}
                self.assertEqual(self.api.post(review).status_code, 503)

            path = CLIPS_BASE + f"{clip.id}/captions"
            self.assertEqual(self.api.get(path, headers={"X-ClipFlow-Profile":"absent"}).status_code, 404)
            self.assertEqual(self.api.put(path, json={"expected_version":3}).status_code, 409)
            files = set(storage.rglob("*"))
            with patch.object(caption_editor_service.subprocess,"run",side_effect=subprocess.TimeoutExpired("ffmpeg",600)):
                self.assertEqual(self.api.put(path, json={"edits":[]}).status_code,504)
            self.assertEqual(set(storage.rglob("*")), files)
            self.assertEqual(self.api.put(path, json={"edits":[
                {"index":0, "text":"Test", "start_cs":200, "end_cs":150}]}).status_code, 422)
            res_put = self.api.put(
                CLIPS_BASE + f"{clip.id}/captions",
                json={
                    "edits": [{"index": 0, "text": "Fixed word here", "start_cs": 145, "end_cs": 410}],
                    "framing_mode": "blur_fill",
                    "normalize_audio": True,
                },
            )
            self.assertEqual(res_put.status_code, 200, res_put.text)
            body = res_put.json()
            self.assertEqual(body["version"], 2)
            self.assertEqual(body["edited_events"], 1)
            self.assertEqual(body["framing_mode"], "blur_fill")
            self.assertEqual(body["quality_status"], "passed", self.db.get(ClipAsset, clip.id).quality_report)

            self.assertNotEqual(body["clip_id"], clip.id)
            self.assertEqual(self.api.get(path).json()["events"], res_get.json()["events"])
            retried = self.api.put(path,json=json.loads(res_put.request.content))
            self.assertEqual(retried.json()["clip_id"],body["clip_id"])
            fresh = self.db.get(ClipAsset, body["clip_id"])
            self.assertEqual(fresh.review_status, "pending_review")
            res_after = self.api.get(CLIPS_BASE + f"{fresh.id}/captions").json()
            self.assertEqual(res_after["events"][0]["start"], "0:00:01.45")
            self.assertEqual(res_after["events"][0]["text"], "Fixed word here")

            self.assertEqual(len(res_after["versions"]),2)
            self.assertEqual(len(res_after["waveform"]),160)
            trimmed = dict(trim_start_cs=150, trim_end_cs=900,framing_mode="smart_crop",crop_center=.2)
            for mode in ("pad","blur_fill","smart_crop"):
                preview=self.api.post(CLIPS_BASE+f"{fresh.id}/caption-preview",json={
                    "framing_mode":mode,"crop_center":.2 if mode=="smart_crop" else None,"preview_cs":200})
                self.assertEqual(preview.status_code,200,preview.text[:150])
                self.assertTrue(preview.json()["image"].startswith("/9j/"))
            self.assertEqual(self.api.put(path,json=dict(trim_start_cs=900,trim_end_cs=1450)).status_code,422)
            short = self.api.put(CLIPS_BASE+f"{fresh.id}/captions",json=trimmed)
            self.assertEqual(short.status_code,200,short.text)
            child = self.db.get(ClipAsset,short.json()["clip_id"])
            self.assertEqual(child.version,3)
            self.assertEqual(child.duration_seconds,7.5)
            self.assertEqual(self.db.get(Candidate,child.candidate_id).start_seconds,2.5)
            revised=self.api.get(CLIPS_BASE+f"{child.id}/captions").json()
            self.assertEqual(revised["events"][0]["start"],"0:00:00.00")
            self.assertEqual(revised["events"][0]["end"],"0:00:02.60")
            self.assertEqual(len(revised["versions"]),3)

    def test_lower_face_motion_and_static_fallback(self):
        import numpy as np
        still=np.zeros((120,240),dtype=np.uint8)
        talking=still.copy()
        talking[50:69,155:195]=210
        faces=[(0,0,110,110),(135,0,80,80)]
        self.assertEqual(clip_renderer.speaking_face(still,[still]*3,faces),faces[0])
        self.assertEqual(clip_renderer.speaking_face(still,[talking,still,talking],faces),faces[1])
        self.assertEqual(clip_renderer.speaking_face(still,[talking,still,talking],faces,[0,0,0]),faces[0])
        self.assertEqual(clip_renderer.speaking_face(still,[talking,still,talking],faces,[900,500,850]),faces[1])

    def test_worker_heartbeats_alerts_and_supervisor_pass(self):
        now = datetime.now(timezone.utc)
        record_heartbeat(self.db, "processing", status="healthy", cycle_ms=120, items_processed=2, now=now)
        record_heartbeat(
            self.db, "autopilot", status="healthy", cycle_ms=50, items_processed=0, now=now - timedelta(minutes=10)
        )
        sent = []
        http = self.enterContext(
            httpx.Client(transport=httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(204))[1]))
        )
        with patch.dict(os.environ, {"CLIPFLOW_ALERT_WEBHOOK_URL": "https://hooks.example.com/clipflow"}):
            alert = emit_alert(
                self.db, self.workspace_id, severity="warning", category="token_expiry", message="Refresh needed", http=http
            )
        self.db.commit()
        self.assertTrue(alert["webhook_sent"])
        self.assertEqual(len(sent), 1)

        health = self.api.get(OPS_BASE + "health").json()
        self.assertEqual(health["active_alert_count"], 1)
        self.assertEqual(health["status"], "degraded")
        self.assertIn("autopilot", health["worker_issues"])
        self.assertNotIn("processing", health["worker_issues"])
        by_name = {w["worker_name"]: w for w in health["workers"]}
        self.assertEqual(by_name["processing"]["status"], "healthy")
        self.assertEqual(by_name["autopilot"]["status"], "stale")
        self.assertEqual(by_name["delivery"]["status"], "not_started")

        ack = self.api.post(OPS_BASE + f"alerts/{alert['id']}/acknowledge")
        self.assertEqual(ack.status_code, 200)
        self.assertEqual(self.api.get(OPS_BASE + "health").json()["active_alert_count"], 0)

        # Unified supervisor pass records heartbeats cleanly
        sup = run_supervised_pass(self.factory, self.workspace_id)
        self.assertEqual(sup["errors"], [])
        self.assertEqual(sup["delivery"]["status"], "healthy")
        self.assertEqual(sup["lifecycle"]["status"], "healthy")
        self.db.expire_all()
        post_health = {w["worker_name"]: w["status"] for w in list_worker_health(self.db)}
        self.assertEqual(post_health["supervisor"], "healthy")
        self.assertEqual(post_health["delivery"], "healthy")
        self.assertEqual(post_health["lifecycle"], "healthy")

    def test_s3_r2_sigv4_media_staging(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip.mp4"
        tmp.write_bytes(b"mp4-binary-payload")
        seen = []

        def handle(r):
            seen.append(r)
            self.assertEqual(r.method, "PUT")
            self.assertIn("AWS4-HMAC-SHA256", r.headers["authorization"])
            self.assertEqual(r.content, b"mp4-binary-payload")
            return httpx.Response(200)

        http = self.enterContext(httpx.Client(transport=httpx.MockTransport(handle)))
        env = {
            "CLIPFLOW_MEDIA_HOST_ENDPOINT": "https://acct.r2.cloudflarestorage.com",
            "CLIPFLOW_MEDIA_HOST_BUCKET": "clipflow-media",
            "CLIPFLOW_MEDIA_HOST_REGION": "auto",
            "CLIPFLOW_MEDIA_HOST_ACCESS_KEY": "AKIA_TEST",
            "CLIPFLOW_MEDIA_HOST_SECRET_KEY": "SECRET_TEST",
            "CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL": "",
        }
        import hashlib
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        env.update(GLOBAL_DRY_RUN="false", CLIPFLOW_LIVE_PUBLISHING_ENABLED="1")
        with patch.dict(os.environ,{**env,"GLOBAL_DRY_RUN":"true"}), self.assertRaises(MediaHostingError):
            stage_clip_media(tmp,"clips/abc.mp4",http=http,expected_digest=digest)
        with patch.dict(os.environ,env), self.assertRaises(MediaHostingError):
            stage_clip_media(tmp,"clips/abc.mp4",http=http,expected_digest="0"*64)
        self.assertFalse(seen)
        with patch.dict(os.environ, env):
            staged = stage_clip_media(tmp, "clips/abc.mp4", http=http, expected_digest=digest)
        self.assertEqual(len(seen), 1)
        self.assertEqual(staged["url_mode"], "presigned_get")
        self.assertIn("X-Amz-Signature=", staged["media_url"])

        # Loopback endpoints rejected
        with patch.dict(os.environ, {**env, "CLIPFLOW_MEDIA_HOST_ENDPOINT": "http://127.0.0.1:9000"}):
            with self.assertRaises(MediaHostingError):
                stage_clip_media(tmp, "clips/abc.mp4", http=http, expected_digest=digest)

    def test_score_calibration_and_openai_transcription_provider(self):
        # Before 3 verified scored posts -> insufficient_data
        before = self.api.get(OPS_BASE + "calibration").json()
        self.assertEqual(before["status"], "insufficient_data")

        # Seed 3 verified plans with distinct final scores & monotonically higher views
        now = datetime.now(timezone.utc)
        base_score = self.db.scalar(
            select(ClipScore).where(ClipScore.scoring_stage == "final").limit(1)
        )
        clip0_id = base_score.clip_asset_id
        base_score.overall_score = 88.0
        base_score.created_at = now - timedelta(days=1)
        for idx, (sc_val, views_val, ret_val) in enumerate([(88.0, 9000, 82.0), (72.0, 3200, 61.0), (52.0, 600, 40.0)]):
            if idx == 0:
                cid = clip0_id
            else:
                job = self.db.scalar(select(ProcessingJob))
                cand = Candidate(
                    processing_job_id=job.id,
                    attempt_number=1,
                    source_candidate_id=f"cal_{idx}",
                    start_seconds=idx * 10,
                    end_seconds=idx * 10 + 30,
                    title=f"Cal {idx}",
                    engagement_score=int(sc_val),
                )
                self.db.add(cand)
                self.db.flush()
                c = ClipAsset(
                    candidate_id=cand.id,
                    title=cand.title,
                    clip_path=f"storage/processing_results/cal_{idx}.mp4",
                    file_size_bytes=100,
                    duration_seconds=30,
                    quality_status="passed",
                )
                self.db.add(c)
                self.db.flush()
                self.db.add(
                    ClipScore(
                        candidate_id=cand.id,
                        clip_asset_id=c.id,
                        policy_id=base_score.policy_id,
                        scoring_stage="final",
                        overall_score=sc_val,
                        confidence_score=80.0,
                        evidence=base_score.evidence,
                        reasoning="Calibration fixture",
                        created_at=now - timedelta(days=1),
                        eligibility_status="eligible",
                        blockers=[],
                        model_name="test-model",
                        scoring_engine_version="1.0",
                        policy_snapshot=base_score.policy_snapshot,
                    )
                )
                cid = c.id
            _, _, plan = seed_verified_plan(
                self.db,
                self.workspace_id,
                cid,
                handle=f"cal_{idx}",
                planned_at=now - timedelta(hours=idx + 2),
                remote_id=f"cal_vid_{idx}",
            )
            record_snapshot(
                self.db,
                self.workspace_id,
                plan_id=plan.id,
                observed_at=now - timedelta(minutes=idx + 5),
                views=views_val,
                retention_pct=ret_val,
            )
        self.db.commit()

        cal = self.api.get(OPS_BASE + "calibration").json()
        self.assertEqual(cal["status"], "calibrated")
        self.assertEqual(cal["sample_posts"], 3)
        self.assertGreater(cal["views_correlation"], 0.9)
        self.assertGreater(cal["retention_correlation"], 0.95)
        self.assertEqual(len(cal["tiers"]), 3)
        # A late score predating the snapshot is still post-publication.
        from app.models import PanelSession, DeliveryEvent
        from app.services.analytics_feedback import editorial_feedback
        event = self.db.scalar(select(DeliveryEvent).where(
            DeliveryEvent.plan_id == plan.id, DeliveryEvent.state == "submitting"))
        event.media_sha256 = "a" * 64
        panel = PanelSession(workspace_id=self.workspace_id, clip_asset_id=cid, platform="YouTube Shorts",
                             created_at=now - timedelta(days=1), summary="fixture", verdict="nominated",
                             average_score=77, media_sha256="b" * 64)
        self.db.add(panel)
        self.db.commit()
        self.assertEqual(editorial_feedback(self.db, self.workspace_id)["panels"], [])
        panel.media_sha256 = event.media_sha256
        self.db.commit()
        self.assertEqual(editorial_feedback(self.db, self.workspace_id)["panels"][0]["samples"], 1)
        from app.models import PanelVote
        panel.vision_model = "fixture"
        for i in range(panel.panel_size):
            self.db.add(PanelVote(session_id=panel.id,persona_id=f"test_{i}",persona_name="Test",
                persona_role="Test",vote="nominate",score=70,hook_reaction="Test",critique="Test",
                created_at=panel.created_at))
        self.db.commit()
        judges = editorial_feedback(self.db, self.workspace_id)["judges"]
        self.assertEqual(len(judges),5)
        self.assertIsNone(judges[0]["correlation"])
        self.assertEqual(judges[0]["samples"],1)
        panel.created_at = now - timedelta(hours=1)
        self.db.commit()
        self.assertEqual(editorial_feedback(self.db, self.workspace_id)["panels"], [])
        base_score.created_at = now - timedelta(hours=1)
        self.db.commit()
        after = self.api.get(OPS_BASE + "calibration").json()
        self.assertEqual(after["sample_posts"], 2)
        self.assertEqual(after["status"], "insufficient_data")

        # OpenAI transcription provider without API key fails closed with 503
        with patch.dict(os.environ, {"CLIPFLOW_TRANSCRIPTION_PROVIDER": "openai", "OPENAI_API_KEY": ""}):
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as ctx:
                transcription_service._transcribe_with_openai(Path("/tmp/nonexistent.wav"), "en")
            self.assertEqual(ctx.exception.status_code, 503)
