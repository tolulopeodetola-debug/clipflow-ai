import io
import json
import os
import subprocess
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from sqlalchemy import select
import test_operator
from app.models import ProcessingJob, SourceEntry, Video
from app.services import link_import, video_service

BASE = "http://testserver/api/v1/sources"
FILE = "https://cdn.example.org/video.mp4?signature=private-value"
WATCH = "https://www.youtube.com/watch?v=7yUMVCDYZXs"


class FileImports(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(video_service, "UPLOAD_DIR", self.root))
        self.enterContext(patch.dict(os.environ, CLIPFLOW_AI_PROVIDER="ollama"))
        self.conn = self.enterContext(patch.object(link_import, "HTTPSConnection")).return_value
        self.enterContext(patch.object(link_import.socket, "getaddrinfo",
                                       return_value=[(0,0,0,"",("93.184.216.34",443))]))
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.headers = Message()
        self.response.headers["Content-Type"] = "video/mp4"
        self.response.getheader.side_effect = self.response.headers.get

    def video(self):
        path = self.root / "fixture.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=160x90:duration=2",
                        "-c:v","libx264",str(path)], check=True)
        self.response.read.side_effect = [path.read_bytes(), b""]

    def send(self, links="", file=None):
        response = self.api.post(BASE + "/acquire", headers={"X-ClipFlow-Import":"authorized"},
            data={"links":links,"queue":"true"}, files={"file":("links.xlsx",file)} if file else None)
        self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn("private-value",response.text)
        return [json.loads(line) for line in response.text.splitlines()]

    def test_paste_retry_and_local_job(self):
        self.video()
        rows = self.send("bad\n"+FILE+"\n"+FILE)
        self.assertEqual([r["status"] for r in rows], ["failed","queued","existing"], rows)
        job = self.db.get(ProcessingJob, rows[1]["job_id"])
        video = self.db.get(Video, job.video_id)
        self.assertEqual(video.source_type,"direct")
        self.assertTrue((self.root / video.stored_filename).exists())
        self.assertFalse(rows[1]["publishing_authorized"])
        self.assertNotIn("private-value", self.api.get(BASE).text)
        self.conn.request.assert_called_once()

    def test_workbook_links_existing_youtube_reference(self):
        self.assertEqual(self.send(WATCH)[0]["status"],"needs_media")
        self.conn.request.assert_not_called()
        self.video()
        data = io.BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("xl/worksheets/sheet1.xml",f"""<worksheet><sheetData>
                <row r="1"><c r="A1"><v>URL</v></c></row>
                <row r="2"><c r="A2"><v>{WATCH}</v></c><c r="D2"><v>{FILE}</v></c></row>
                <row r="3"><c r="A3"><v>{WATCH}</v></c><c r="D3"><f>BAD()</f></c></row>
                </sheetData></worksheet>""")
        rows = self.send(file=data.getvalue())
        self.assertEqual([r["status"] for r in rows],["queued","failed"],rows)
        entry = self.db.scalar(select(SourceEntry).where(SourceEntry.identity=="youtube:7yUMVCDYZXs"))
        self.assertEqual(entry.video_id,rows[0]["video_id"])

    def test_no_silent_acquisition(self):
        self.assertEqual(self.api.post(BASE+"/acquire", data={"links":FILE}).status_code,403)
        self.conn.request.assert_not_called()

    def test_private_hosts_redirects_and_oversize(self):
        for ip in ("127.0.0.1","169.254.169.254","::1","10.1.2.3"):
            with patch.object(link_import.socket, "getaddrinfo", return_value=[(0,0,0,"",(ip,443))]):
                self.assertEqual(self.send(FILE)[0]["status"],"failed")
        self.conn.request.assert_not_called()
        self.response.status=302
        self.assertEqual(self.send(FILE)[0]["status"],"failed")
        self.response.status=200
        self.response.headers["Content-Length"]=str(2**32)
        self.assertEqual(self.send(FILE)[0]["status"],"failed")
        self.response.read.assert_not_called()

    def test_invalid_video_never_linked(self):
        self.response.read.side_effect=[b"not video",b""]
        self.assertEqual(self.send(FILE)[0]["status"],"failed")
        self.assertFalse(list(self.root.iterdir()))

    def test_direct_connection_pins_public_address_with_original_tls_host(self):
        self.video()
        self.send(FILE)
        with patch.object(link_import.socket, "create_connection") as dial:
            self.conn._create_connection(("cdn.example.org",443))
            dial.assert_called_once_with(("93.184.216.34",443), timeout=25)
        self.assertTrue(self.conn.request.call_args.args[1].startswith("/video.mp4?"))

    def test_cloud_configuration_does_not_queue_processing(self):
        self.video()
        with patch.dict(os.environ, CLIPFLOW_AI_PROVIDER="openai"):
            result = self.send(FILE)[0]
        self.assertIn("File saved",result["detail"])
        entry = self.db.scalar(select(SourceEntry).where(SourceEntry.platform=="direct"))
        self.assertEqual(entry.status, "linked")
        self.assertIsNone(self.db.scalar(select(ProcessingJob).where(ProcessingJob.video_id==entry.video_id)))

    def test_saved_reference_resolves_original_and_queues_once(self):
        with patch.dict(os.environ, CLIPFLOW_ORIGINALS_DIR=str(self.root)):
            self.assertEqual(self.send(WATCH)[0]["status"], "needs_media")
            self.video()
            original = self.root / "7yUMVCDYZXs.mp4"
            (self.root / "fixture.mp4").rename(original)
            before = original.read_bytes()
            result = self.send("https://youtu.be/7yUMVCDYZXs")[0]
            self.assertEqual(result["status"], "queued", result)
            self.assertEqual(original.read_bytes(), before)
            self.assertEqual(self.send(WATCH)[0]["status"], "existing")
            self.assertEqual(self.db.get(Video, result["video_id"]).source_type, "originals")
            self.assertFalse(result["publishing_authorized"])
            self.conn.request.assert_not_called()

    def test_workbook_resolves_https_library_without_column_d(self):
        self.video()
        data = io.BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("xl/worksheets/sheet1.xml", f"""<worksheet><sheetData>
              <row r="1"><c r="A1"><v>{WATCH}</v></c></row></sheetData></worksheet>""")
        with patch.dict(os.environ, CLIPFLOW_YOUTUBE_ORIGINALS_BASE="https://cdn.example.org/media"):
            result = self.send(file=data.getvalue())[0]
        self.assertEqual(result["status"], "queued", result)
        self.assertEqual(self.conn.request.call_args.args[1], "/media/7yUMVCDYZXs.mp4")

    def test_original_symlink_and_ambiguous_files_fail_closed(self):
        self.video()
        match = self.root / "7yUMVCDYZXs.mp4"
        with patch.dict(os.environ, CLIPFLOW_ORIGINALS_DIR=str(self.root)):
            match.symlink_to(self.root / "fixture.mp4")
            self.assertEqual(self.send(WATCH)[0]["status"], "failed")
            match.with_suffix(".mov").touch()
            self.assertIn("Multiple originals", self.send(WATCH)[0]["detail"])
            self.conn.request.assert_not_called()

    def test_youtube_downloader_requires_specific_approval(self):
        from app.services import youtube_import
        with patch.object(video_service, "BACKEND_DIR", self.root), patch.object(
                youtube_import.subprocess, "run") as run:
            folder = self.root / "storage" / "youtube-approvals"
            folder.mkdir(parents=True)
            (folder / "abcdefghijk.txt").write_text("fixture only")
            self.assertEqual(self.send(WATCH)[0]["status"], "needs_media")
            run.assert_not_called()
            (folder / "7yUMVCDYZXs.txt").write_text("fixture only")
            result = self.send(WATCH)[0]
            self.assertEqual(result["status"], "failed")
            self.assertEqual(run.call_args.args[0][-1], WATCH)
            self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
