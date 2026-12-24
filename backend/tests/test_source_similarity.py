from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_operator
from app.models import Video
from app.services import source_similarity as similarity, video_service
from app.services.source_registry import register


class SimilarityTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(video_service, "UPLOAD_DIR", self.root))
        self.video = self.db.get(Video, self.video_id)
        self.url = "http://testserver/api/v1/sources/" + self.video_id + "/similarity"

    def test_registered_duplicate_and_missing_media(self):
        other = Video(id=str(uuid4()), workspace_id=self.video.workspace_id,
                      original_filename="other.mp4", stored_filename="other.mp4",
                      file_size_bytes=10, status="uploaded", source_type="upload")
        self.db.add(other)
        for video in (self.video, other):
            register(self.db, video.workspace_id, str(uuid4()), "upload", 1,
                     "sha256:" + "a"*64, video=video)
        self.db.commit()
        answer = self.api.post(self.url).json()
        self.assertIn(dict(video_id=other.id,name="other.mp4",reason="exact"), answer["matches"])
        self.assertEqual(self.api.post(self.url.replace(self.video_id,str(uuid4()))).status_code,404)

    def test_unavailable_or_unsafe(self):
        (self.root/"link").symlink_to(Path(__file__))
        with patch.object(similarity, "probe") as probe:
            for name in ("link", "../outside", str(Path(__file__).absolute()), "missing"):
                self.assertIsNone(similarity.fingerprint(name))
            probe.assert_not_called()
        self.assertIsNone(similarity.compare(None, None))
        self.assertFalse(similarity.compare((1,[1]*5),(2,[1]*5)))
        self.assertFalse(similarity.compare((1,[0]*5),(1,[2**256-1]*5)))

    def test_transcode_and_flat_frames(self):
        def run(*args):
            subprocess.run(["ffmpeg","-v","error",*args],cwd=self.root,check=True)
        run("-f","lavfi","-i","testsrc2=size=320x180:rate=10:duration=2","a.mp4")
        run("-i","a.mp4","-vf","scale=160:90","b.mp4")
        run("-f","lavfi","-i","color=black:duration=1","blank.mp4")
        self.assertTrue(similarity.compare(similarity.fingerprint("a.mp4"),
                                           similarity.fingerprint("b.mp4")))
        self.assertIsNone(similarity.fingerprint("blank.mp4"))
