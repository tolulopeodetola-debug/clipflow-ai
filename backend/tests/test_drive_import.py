import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy import select

import test_operator
from app.models import Video
from app.services import drive_import, video_service

BASE = "http://testserver/api/v1/sources"
FILE = "abcdefghijklmnopqr"


class DriveImportTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(video_service, "UPLOAD_DIR", self.root))
        self.enterContext(patch.dict(os.environ, CLIPFLOW_DRIVE_IMPORT="1",
                                     CLIPFLOW_DRIVE_ACCESS_TOKEN="synthetic-token"))
        self.url = self.add_reference(FILE)
        self.payload = b"example bytes"
        self.requests = []
        self.info = {}
        self.status = 200
        self.media_status = 200
        self.headers = {}
        self.body = self.payload
        client = httpx.Client
        self.enterContext(patch.object(drive_import.httpx, "Client",
            side_effect=lambda **kwargs: client(transport=httpx.MockTransport(self.handle), **kwargs)))

    def add_reference(self, key):
        response = self.api.post(BASE + "/links", json={"links":["https://drive.google.com/file/d/"+key+"/view"]})
        return BASE + "/" + response.json()["rows"][0]["id"] + "/drive"

    def handle(self, request):
        self.requests.append(request)
        self.assertEqual(request.url.host, "www.googleapis.com")
        self.assertEqual(request.headers["authorization"], "Bearer synthetic-token")
        self.assertNotIn("synthetic-token", str(request.url))
        if request.url.params.get("alt") == "media":
            return httpx.Response(self.media_status, content=self.body, headers=self.headers)
        return httpx.Response(self.status, json={
            "id":request.url.path.split("/")[-1], "name":"example.mp4", "mimeType":"video/mp4",
            "size":str(len(self.payload)), "sha256Checksum":hashlib.sha256(self.payload).hexdigest(),
            "capabilities":{"canDownload":True}, "trashed":False, **self.info})

    def acquire(self):
        return self.api.post(self.url, json={"authorized":True})

    def test_authorization_required(self):
        with patch.dict(os.environ, CLIPFLOW_DRIVE_IMPORT="0"):
            self.assertEqual(self.acquire().status_code,503)
        self.assertEqual(self.api.post(self.url,json={"authorized":False}).status_code,422)
        self.assertEqual(self.api.post(self.url,json={"authorized":"true"}).status_code,422)
        self.assertFalse(self.requests)

    def test_provider_errors_are_redacted(self):
        for status in (401,403,404,429,302,503):
            self.status = status
            response = self.acquire()
            self.assertGreaterEqual(response.status_code,400)
            self.assertNotIn("synthetic-token",response.text)
        self.assertEqual(len(self.requests),6)

    def test_unsafe_metadata_cannot_start_transfer(self):
        for invalid in ({"capabilities":{"canDownload":False}}, {"trashed":True}, {"size":str(2**32)},
                        {"mimeType":"text/html"}, {"id":"other"}, {"sha256Checksum":None}):
            self.info = invalid
            self.assertGreaterEqual(self.acquire().status_code,400)
        self.assertEqual(len(self.requests),6)

    def test_partial_resume_duplicate_and_rights(self):
        path = self.root / "synthetic.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=5:duration=2", "-c:v", "libx264", str(path)], check=True)
        self.payload = path.read_bytes()
        self.body = self.payload[:90]
        self.assertEqual(self.acquire().status_code,502)
        self.body = self.payload[90:]
        self.media_status = 206
        self.headers = {"Content-Range":f"bytes 90-{len(self.payload)-1}/{len(self.payload)}"}
        result = self.acquire()
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.requests[-1].headers["range"], "bytes=90-")
        video = self.db.get(Video,result.json()["video_id"])
        self.assertEqual((self.root/video.stored_filename).read_bytes(), self.payload)
        self.assertEqual(video.source_type,"drive")
        self.assertFalse(self.api.get(f"videos/{video.id}/rights").json()["content_rights_confirmed"])
        self.assertEqual(self.acquire().status_code,409)
        self.url = self.add_reference(FILE+"b")
        self.assertEqual(self.acquire().status_code,409)
        self.assertEqual(len(self.requests),5)

    def test_bad_range_and_checksum_and_invalid_video(self):
        self.media_status = 206
        self.headers = {"Content-Range":"bytes 1-2/3"}
        self.assertEqual(self.acquire().status_code,502)
        self.media_status = 200
        self.body = b"z"*len(self.payload)
        self.assertEqual(self.acquire().status_code,422)
        self.body = self.payload
        self.assertEqual(self.acquire().status_code,422)
        self.assertEqual(len(self.db.scalars(select(Video)).all()),1)

    def test_paired_drive_import_retains_social_reference(self):
        import json
        from app.models import SourceEntry
        path = self.root / "paired.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=160x90:duration=1",
                        "-c:v","libx264",str(path)], check=True)
        self.body = self.payload = path.read_bytes()
        result = self.api.post(BASE + "/acquire", headers={"X-ClipFlow-Import":"authorized"},
            data={"links":"https://youtu.be/7yUMVCDYZXs\thttps://drive.google.com/file/d/"+FILE+"/view"})
        row = json.loads(result.text)
        self.assertEqual(row["status"],"linked",row)
        source = self.db.scalar(select(SourceEntry).where(SourceEntry.identity=="youtube:7yUMVCDYZXs"))
        self.assertEqual(source.video_id,row["video_id"])
        self.assertFalse(row["publishing_authorized"])
