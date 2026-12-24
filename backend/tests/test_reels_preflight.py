import tempfile
import unittest
from pathlib import Path
from fastapi import HTTPException
from app.services.reels_preflight import evaluate, inspect


class ReelChecks(unittest.TestCase):
    def setUp(self):
        self.media = dict(width=720,height=1280,fps=30,duration=60,size=123456,video="h264",
                          audio="aac",sample_rate=48000,video_bps=2000000,audio_bps=128000,
                          square_pixels=True)

    def test_profile_boundaries(self):
        for name in ("Instagram Reels","Facebook Reels"):
            report = evaluate(name,self.media)
            self.assertTrue(all(report["checks"].values()))
            self.assertFalse(report["publishing_authorized"])
        for change in (dict(fps=22),dict(duration=61),dict(width=721),dict(square_pixels=False)):
            self.assertFalse(all(evaluate("Facebook Reels",{**self.media,**change})["checks"].values()))
        for change in (dict(fps=61),dict(duration=901),dict(video_bps=0),dict(sample_rate=44100),
                       dict(audio="opus"),dict(video="av1"),dict(size=1000000001)):
            self.assertFalse(all(evaluate("Instagram Reels",{**self.media,**change})["checks"].values()))

    def test_unavailable_media_and_wrong_platform(self):
        with self.assertRaises(HTTPException):
            evaluate("Threads",self.media)
        with tempfile.TemporaryDirectory() as t:
            file = Path(t)/"bad.mp4"
            file.write_bytes(b"invalid")
            with self.assertRaises(HTTPException):
                inspect(file)
