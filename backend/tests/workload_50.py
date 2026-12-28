"""Opt-in offline capacity drill. Run in a disposable checkout via unittest discovery."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import isolated_data
import test_scoring_engine
from app.models import Workspace
from app.services import (caption_service, clip_persistence_service, clip_renderer,
    job_completion_service, pipeline_scoring_service, pipeline_service,
    processing_job_service as jobs, video_processing, video_service)
from app.services.production_metrics import production_metrics
from app.services.scoring_contracts import SCORING_DIMENSIONS


class OfflineCapacity(unittest.TestCase):
    def setUp(self):
        db = isolated_data.scoring_session(self)
        workspace = db.scalar(select(Workspace))
        workspace.slug = video_service.DEFAULT_WORKSPACE_SLUG
        wid = workspace.id
        db.commit()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        factory = sessionmaker(db.get_bind())
        for module in (jobs, video_service, job_completion_service, pipeline_scoring_service):
            self.enterContext(patch.object(module, "SessionLocal", factory))
        for module in (video_service, video_processing, clip_renderer, caption_service,
                       pipeline_service, clip_persistence_service):
            for name, value in vars(module).items():
                if name.endswith("_DIR") and isinstance(value, Path):
                    path = root / value.relative_to(isolated_data.ROOT)
                    path.mkdir(parents=True, exist_ok=True)
                    self.enterContext(patch.object(module, name, path))
        self.enterContext(patch.dict("os.environ", CLIPFLOW_WATERMARKS=""))
        fixture = test_scoring_engine.ScoringEngineTests()
        fixture.setUp()
        def respond(data, **kwargs):
            return fixture.make_response(data, missing=SCORING_DIMENSIONS)
        self.enterContext(patch("app.services.scoring_engine.request_ai_assessment",side_effect=respond))
        self.db, self.wid, self.root, self.factory = db, wid, root, factory

    def test_fifty_intervals(self):
        db, wid, root = self.db, self.wid, self.root
        queue = []
        for size in ("320x180","180x320","240x240","360x240","240x360"):
            media = root / (size+".mp4")
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                f"testsrc2=size={size}:rate=24:duration=111","-f","lavfi","-i",
                "anullsrc=r=48000:cl=stereo","-shortest","-c:v","libx264","-preset","veryfast",
                "-c:a","aac",str(media)],check=True,timeout=90)
            with media.open("rb") as stream:
                result = asyncio.run(video_service.save_video(UploadFile(stream,filename=media.name)))
            self.assertFalse(result["duplicate"])
            queue.append(result["video_id"])
        start = monotonic()
        for vid in queue:
            jobs.create_job(vid,max_clips=10,language="en")
        outputs = set()
        for index in range(len(queue)):
            job = jobs.claim_next_job()
            vid = job["video_id"]
            transcript = dict(video_id=vid,language="en",duration_seconds=111,
                              words=[dict(text="Fixture",start=i,end=i+.8) for i in range(110)])
            moments = dict(video_id=vid,video_duration_seconds=111,candidates=[
                dict(candidate_id=f"{vid}_{i}",title=f"Interval {i}",start=i*11,end=(i+1)*11,
                     engagement_score=80) for i in range(10)])
            for folder,payload in [(caption_service.TRANSCRIPT_DIR,transcript),
                                   (caption_service.CANDIDATE_DIR,moments)]:
                (folder/(vid+".json")).write_text(json.dumps(payload))
            with (patch.object(pipeline_service,"transcribe_audio",return_value=transcript),
                  patch.object(pipeline_service,"detect_moments",return_value=moments)):
                result = pipeline_service.execute_pipeline(job["job_id"])
            self.assertEqual(result["status"],"completed")
            self.assertEqual(result["summary"]["reviewable_clips"],10)
            for stage in ("preliminary_scoring","final_scoring"):
                self.assertEqual(result[stage]["summary"]["scored"],10)
            for row in result["clips"]:
                self.assertEqual(row["status"],"passed_with_warnings")
                outputs.add(row["clip_asset_id"])
            print("Completed",index+1,"jobs and",len(outputs),"renders",flush=True)
        elapsed = monotonic()-start
        self.assertIsNone(jobs.claim_next_job())
        self.assertEqual(len(outputs),50)
        metrics = production_metrics(db,wid,datetime.now(timezone.utc))
        self.assertEqual(metrics["new_segments_last_24h"],50)
        self.assertEqual(metrics["repeat_renders_last_24h"],0)
        print("Seconds",round(elapsed,2),"New segments",metrics["new_segments_last_24h"],
              "Processing median",metrics["median_processing_seconds"],flush=True)

    def test_five_profile_renders(self):
        """Real concurrent extraction, FFmpeg, QC and scoring persistence."""
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from app.db import session
        from app.services.profile_context import use_profile, get_active_profile_slug
        from app.services.profiles_service import create_profile
        from app.workers import processing_worker

        for module in (session, processing_worker):
            self.enterContext(patch.object(module, "SessionLocal", self.factory))
        media = self.root / "shared.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=24:duration=12", "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264",
                        "-preset", "veryfast", "-c:a", "aac", str(media)], check=True, timeout=90)
        owners = {}
        for slug in ("sport", "music", "science", "gaming", "design"):
            with self.factory.begin() as db:
                profile = create_profile(db, name=slug, slug=slug, watermark_handle="@"+slug,
                                         framing_mode="pad", max_clips_per_video=1)
            with use_profile(slug), media.open("rb") as stream:
                video = asyncio.run(video_service.save_video(UploadFile(stream, filename=media.name)))
            self.assertFalse(video["duplicate"])
            vid = video["video_id"]
            job = jobs.create_job(vid)
            owners[vid] = (slug, profile["id"], job["job_id"])

        together = Barrier(4, timeout=30)
        from itertools import count
        arrivals = count()

        def transcript(video_id, language):
            if next(arrivals) < 4:
                together.wait()
            slug = owners[video_id][0]
            self.assertEqual(get_active_profile_slug(), slug)
            self.assertEqual(clip_renderer.workspace_watermark(video_id), "@"+slug)
            data = dict(video_id=video_id, language="en", duration_seconds=12,
                        words=[dict(text=slug, start=i, end=i+.8) for i in range(11)])
            (caption_service.TRANSCRIPT_DIR / (video_id+".json")).write_text(json.dumps(data))
            return data

        def moments(vid):
            data = dict(video_id=vid, video_duration_seconds=12, candidates=[
                dict(candidate_id=f"{vid}_0", title=owners[vid][0], start=0, end=11,
                     engagement_score=80)])
            (caption_service.CANDIDATE_DIR / (vid+".json")).write_text(json.dumps(data))
            return data

        with (patch.object(pipeline_service, "transcribe_audio", transcript),
              patch.object(pipeline_service, "detect_moments", moments),
              ThreadPoolExecutor(max_workers=4) as pool):
            self.assertEqual(list(pool.map(processing_worker.process_next_job, [4]*5)), [True]*5)
        assets = set()
        for vid, (slug, workspace, job_id) in owners.items():
            job = jobs.get_job(job_id)
            self.assertEqual(job["status"], "completed", job["error_message"])
            self.assertEqual(job["max_clips"], 1)
            result = pipeline_service.get_pipeline_result(job_id)
            self.assertEqual(result["video_id"], vid)
            self.assertEqual(result["summary"]["reviewable_clips"], 1)
            for stage in ("preliminary_scoring", "final_scoring"):
                self.assertEqual(result[stage]["summary"]["scored"], 1)
            assets.add(result["clips"][0]["clip_asset_id"])
            metrics = production_metrics(self.db, workspace, datetime.now(timezone.utc))
            self.assertEqual(metrics["new_segments_last_24h"], 1)
        self.assertEqual(len(assets), 5)
