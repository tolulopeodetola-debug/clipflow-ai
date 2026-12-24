import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import cv2
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import Video
from app.services import caption_service, clip_renderer
from isolated_data import scoring_session


class VerticalRenderTests(unittest.TestCase):
    def test_workspace_brand_isolation(self):
        db = scoring_session(self)
        video_id = db.scalar(select(Video.id))
        with patch("app.db.session.SessionLocal", sessionmaker(db.get_bind())):
            with patch.dict(os.environ, CLIPFLOW_WATERMARKS='{"other":"@Other"}'):
                self.assertIsNone(clip_renderer.workspace_watermark(video_id))
            with patch.dict(os.environ, CLIPFLOW_WATERMARKS='{"test":"@Test"}'):
                self.assertEqual(clip_renderer.workspace_watermark(video_id), "@Test")

    def test_invalid_brand_rejected(self):
        for value in [" ", "a" * 25, "x',crop=1", "%{text}", 12]:
            with self.assertRaises(ValueError):
                clip_renderer.vertical_filter(Path("test.ass"), value)

    def test_encoded_geometry_captions_and_brand(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        words = root / "words"
        words.mkdir()
        uploads = root / "uploads"
        uploads.mkdir()
        self.enterContext(patch.multiple(clip_renderer, UPLOAD_DIR=uploads,
                                         CANDIDATE_DIR=root, CLIP_DIR=root))
        self.enterContext(patch.multiple(caption_service, TRANSCRIPT_DIR=words,
                                         CANDIDATE_DIR=root, CAPTION_DIR=root))
        for size, height, brand in [("320x180", 404, "@Test"), ("180x320", 1280, None)]:
            with self.subTest(size=size):
                video = str(uuid4())
                clip = video + "_1"
                subprocess.run([clip_renderer.get_ffmpeg_binary(), "-v", "error", "-f",
                                "lavfi", "-i", f"color=red:size={size}:rate=5:duration=1",
                                "-c:v", "libx264", str(uploads / f"{video}.mp4")], check=True)
                (root / f"{video}.json").write_text(json.dumps({
                    "video_duration_seconds": 1,
                    "candidates": [dict(candidate_id=clip, title="Test", start=0, end=1)]
                }))
                (words / f"{video}.json").write_text(json.dumps({
                    "words": [dict(text="Hello", start=0, end=1)]
                }))
                with patch.object(clip_renderer, "workspace_watermark", return_value=brand):
                    result = clip_renderer.render_clip(video, clip)
                capture = cv2.VideoCapture(result["clip_path"])
                try:
                    ok, frame = capture.read()
                finally:
                    capture.release()
                self.assertTrue(ok)
                self.assertEqual(frame.shape[:2], (1280, 720))
                self.assertAlmostEqual(int((frame[:, 10, 2] > 180).sum()), height, delta=2)
                self.assertEqual(bool(frame[85:140, :, 1].max() > 150), bool(brand))
                self.assertGreater(frame[500:1100, :, 1].max(), 150)
                self.assertEqual(result["captions"]["word_count"], 1)

    def test_pause_and_trim_boundaries_in_decoded_frames(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        words = root / "words"
        words.mkdir()
        uploads = root / "uploads"
        uploads.mkdir()
        self.enterContext(patch.multiple(clip_renderer, UPLOAD_DIR=uploads,
                                         CANDIDATE_DIR=root, CLIP_DIR=root))
        self.enterContext(patch.multiple(caption_service, TRANSCRIPT_DIR=words,
                                         CANDIDATE_DIR=root, CAPTION_DIR=root))
        video = str(uuid4())
        clip = video + "_1"
        subprocess.run([clip_renderer.get_ffmpeg_binary(), "-v", "error", "-f",
                        "lavfi", "-i", "color=red:size=180x320:rate=10:duration=4",
                        "-c:v", "libx264", str(uploads / f"{video}.mp4")], check=True)
        (root / f"{video}.json").write_text(json.dumps({
            "video_duration_seconds": 4,
            "candidates": [dict(candidate_id=clip, title="Test", start=1, end=3)]
        }))
        (words / f"{video}.json").write_text(json.dumps({"words": [
            dict(text="Before", start=.8, end=1.5),
            dict(text="After", start=2.5, end=3.2),
        ]}))
        with patch.object(clip_renderer, "workspace_watermark", return_value=None):
            result = clip_renderer.render_clip(video, clip)
        events = [line for line in Path(result["captions"]["caption_file"]).read_text().splitlines()
                  if line.startswith("Dialogue:")]
        self.assertEqual(len(events), 2)
        self.assertIn("0:00:00.00,0:00:00.50", events[0])
        self.assertNotIn("After", events[0])
        self.assertIn("0:00:01.50,0:00:02.00", events[1])
        self.assertNotIn("Before", events[1])
        capture = cv2.VideoCapture(result["clip_path"])
        visible = []
        try:
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                visible.append(bool(frame[500:1100, :, 1].max() > 150))
        finally:
            capture.release()
        self.assertEqual(visible, [True]*5 + [False]*10 + [True]*5)
