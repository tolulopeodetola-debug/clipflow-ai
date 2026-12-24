"""Exercise the queue, FFmpeg, captions, QC and persistence without providers."""
import json
from datetime import datetime, timedelta, timezone
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import isolated_data
import test_scoring_engine
from app.models import Video, ClipAsset, ClipScore, SourceObservation
from app.services import (caption_service, clip_persistence_service, clip_renderer,
    job_completion_service, pipeline_scoring_service, pipeline_service,
    processing_job_service as jobs, video_processing, video_service)
from app.services.scoring_contracts import SCORING_DIMENSIONS


class OfflinePipeline(unittest.TestCase):
    def test_render_reviewable_attempt(self):
        db = isolated_data.scoring_session(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        factory = sessionmaker(db.get_bind())
        for module in (jobs, video_service, job_completion_service, pipeline_scoring_service):
            self.enterContext(patch.object(module, "SessionLocal", factory))
        for module in (video_service, video_processing, clip_renderer, caption_service,
                       pipeline_service, clip_persistence_service):
            for key, original in vars(module).items():
                if key.endswith("_DIR") and isinstance(original, Path):
                    directory = root / original.relative_to(isolated_data.ROOT)
                    directory.mkdir(parents=True, exist_ok=True)
                    self.enterContext(patch.object(module, key, directory))
        self.enterContext(patch.dict("os.environ", CLIPFLOW_WATERMARKS=""))
        video = db.scalar(select(Video))
        vid = video.id
        video.stored_filename = vid + ".mp4"
        media = video_service.UPLOAD_DIR / video.stored_filename
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=12:duration=13", "-f", "lavfi",
                        "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                        "-c:v", "libx264", "-c:a", "aac", str(media)], check=True, timeout=30)
        now = datetime.now(timezone.utc)
        observation = SourceObservation(video_id=vid, kind="audience_profile", version=1,
            citation="Synthetic report", description="Test audience for the integration fixture",
            observed_at=now, recorded_at=now, expires_at=now+timedelta(days=1))
        db.add(observation)
        video.file_size_bytes = media.stat().st_size
        db.commit()
        observation_ref = "observation:" + observation.id
        db.rollback()
        transcript = dict(video_id=vid, language="en", duration_seconds=13,
                          words=[dict(text="Example", start=i, end=i+.8) for i in range(12)])
        moments = dict(video_id=vid, video_duration_seconds=13, candidates=[
            dict(candidate_id=vid+"_3", title="Example", start=0, end=12, engagement_score=80)])
        for folder, payload in [(caption_service.TRANSCRIPT_DIR, transcript),
                                (caption_service.CANDIDATE_DIR, moments)]:
            (folder / (vid+".json")).write_text(json.dumps(payload))
        fixture = test_scoring_engine.ScoringEngineTests()
        fixture.setUp()
        references = []

        def respond(data, **kwargs):
            references.append([item.reference for item in data.evidence
                               if item.source.value == "duplicate_analysis"])
            return fixture.make_response(data, missing=SCORING_DIMENSIONS)
        expected = []
        for attempt in range(2):
            job = jobs.create_job(vid, max_clips=1, language="en")
            self.assertEqual(jobs.claim_next_job()["job_id"], job["job_id"])
            with (patch.object(pipeline_service, "transcribe_audio", return_value=transcript),
                  patch.object(pipeline_service, "detect_moments", return_value=moments),
                  patch("app.services.scoring_engine.request_ai_assessment", side_effect=respond)):
                result = pipeline_service.execute_pipeline(job["job_id"])
            self.assertEqual(result["status"], "completed", result.get("error_message"))
            self.assertEqual(result["summary"]["reviewable_clips"], 1)
            self.assertEqual(jobs.get_job(job["job_id"])["progress"], 100)
            clip = db.get(ClipAsset, result["clips"][0]["clip_asset_id"])
            self.assertEqual(clip.quality_status, "passed_with_warnings")
            self.assertTrue((root / clip.clip_path).is_file())
            from app.services.reels_preflight import inspect
            media_info = inspect(root / clip.clip_path)
            self.assertEqual((media_info["width"],media_info["height"]),(720,1280))
            scores = db.scalars(select(ClipScore).where(ClipScore.candidate_id == clip.candidate_id)).all()
            self.assertEqual(len(scores), 2)
            for score in scores:
                self.assertEqual(score.evidence["observation_references"], [observation_ref])
            self.assertEqual(references, [expected, expected])
            references.clear()
            expected = ["prior-clip:" + clip.id]
            db.rollback()
