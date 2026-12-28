"""End-to-end tests for the 4 core sourcing flows:
1. Single YouTube link paste -> retrieve -> clip queue
2. Comma-separated multiple YouTube links -> retrieve -> clip queue
3. Excel (.xlsx) workbook import -> retrieve -> clip queue
4. 3-day inactivity YouTube auto-sourcing from registered creators/channels
"""
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import test_operator
from app.models import (
    AutoSourcingRun,
    ContentRightsEvidenceRecord,
    ProcessingJob,
    SourceEntry,
    Video,
)
from app.services import auto_sourcing_service, video_service, youtube_import

BASE = "http://testserver/api/v1/sources"
YT_1 = "https://www.youtube.com/watch?v=11111111111"
YT_2 = "https://youtu.be/22222222222"
YT_3 = "https://www.youtube.com/watch?v=33333333333"
YT_NEW = "44444444444"


def _make_sample_mp4(dest: Path, seed_color: str = "blue") -> bytes:
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"color=c={seed_color}:s=160x90:d=2",
            "-c:v", "libx264", str(dest),
        ],
        check=True,
    )
    return dest.read_bytes()


class SourcingFlowsTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.upload_dir = self.root / "storage" / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.enterContext(patch.object(video_service, "BACKEND_DIR", self.root))
        self.enterContext(patch.object(video_service, "UPLOAD_DIR", self.upload_dir))
        self.enterContext(patch.dict(os.environ, CLIPFLOW_AI_PROVIDER="ollama"))
        self._real_run = subprocess.run
        # Build 3 distinct tiny valid MP4 payloads so SHA-256 deduplication sees distinct files.
        self.mp4_by_id = {
            "11111111111": _make_sample_mp4(self.root / "v1.mp4", "blue"),
            "22222222222": _make_sample_mp4(self.root / "v2.mp4", "red"),
            "33333333333": _make_sample_mp4(self.root / "v3.mp4", "green"),
            YT_NEW: _make_sample_mp4(self.root / "v4.mp4", "yellow"),
        }

    def _fake_yt_dlp(self, args, *pargs, **kwargs):
        if "yt_dlp" not in args:
            return self._real_run(args, *pargs, **kwargs)
        url = args[-1]
        key = url.split("v=")[-1]
        out_idx = args.index("-o") + 1
        Path(args[out_idx]).write_bytes(self.mp4_by_id[key])
        return subprocess.CompletedProcess(args, 0)

    def _fake_metadata(self, key: str) -> dict:
        return {
            "title": f"Demo Clip {key}",
            "uploader": "BrookssGaming",
            "channel_id": "UCr1RN0y4wq2UlujgYvvH4Fw",
            "channel_url": "https://www.youtube.com/channel/UCr1RN0y4wq2UlujgYvvH4Fw",
            "duration": 120,
        }

    def test_legacy_auto_rights_requests_rejected(self):
        response = self.api.post(BASE + "/acquire", headers={"X-ClipFlow-Import": "authorized"},
                                 data={"links": YT_1, "auto_rights": "true"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.api.put(BASE + "/auto-sourcing", json={"auto_record_rights": True}).status_code, 422)

    def test_1_single_youtube_link_retrieve_and_queue(self):
        with (
            patch.object(youtube_import.subprocess, "run", side_effect=self._fake_yt_dlp),
            patch.object(youtube_import, "fetch_video_metadata", side_effect=self._fake_metadata),
        ):
            resp = self.api.post(
                BASE + "/acquire",
                headers={"X-ClipFlow-Import": "authorized"},
                data={
                    "links": YT_1,
                    "niche": "Gaming",
                    "queue": "true",
                    "youtube_approved": "true",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        rows = [json.loads(line) for line in resp.text.splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "queued", rows)
        self.assertIsNotNone(rows[0].get("video_id"))
        self.assertIsNotNone(rows[0].get("job_id"))

        # Creator backfilled automatically from YouTube metadata without publishing rights
        entry = self.db.scalar(select(SourceEntry).where(SourceEntry.identity == "youtube:11111111111"))
        self.assertEqual(entry.creator, "BrookssGaming")
        self.assertEqual(entry.niche, "Gaming")
        rights = self.db.scalar(
            select(ContentRightsEvidenceRecord).where(ContentRightsEvidenceRecord.video_id == rows[0]["video_id"])
        )
        self.assertIsNone(rights)
        self.assertIsNotNone(self.db.get(ProcessingJob, rows[0]["job_id"]))

    def test_2_comma_separated_youtube_links_register_and_acquire(self):
        # First verify JSON /sources/links expands comma-separated links
        reg = self.api.post(
            BASE + "/links",
            json={"links": [f"{YT_1}, {YT_2}"], "creator": "BrookssGaming", "niche": "Gaming"},
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        self.assertEqual(len(reg.json()["rows"]), 2)

        # Now retrieve both via comma-separated /sources/acquire
        with (
            patch.object(youtube_import.subprocess, "run", side_effect=self._fake_yt_dlp),
            patch.object(youtube_import, "fetch_video_metadata", side_effect=self._fake_metadata),
        ):
            resp = self.api.post(
                BASE + "/acquire",
                headers={"X-ClipFlow-Import": "authorized"},
                data={
                    "links": f"{YT_1}, {YT_2}, {YT_1}",
                    "creator": "BrookssGaming",
                    "niche": "Gaming",
                    "queue": "true",
                    "youtube_approved": "true",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        rows = [json.loads(line) for line in resp.text.splitlines()]
        self.assertEqual([r["status"] for r in rows], ["queued", "queued", "existing"], rows)
        self.assertNotEqual(rows[0]["video_id"], rows[1]["video_id"])

    def test_3_excel_workbook_with_custom_header_blank_row_and_comma_cell(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                f"""<worksheet><sheetData>
                    <row r="1"><c r="A1" t="inlineStr"><is><t>YouTube Link</t></is></c>
                               <c r="B1" t="inlineStr"><is><t>Creator</t></is></c></row>
                    <row r="2"><c r="A2" t="inlineStr"><is><t>{YT_1}, {YT_2}</t></is></c>
                               <c r="B2" t="inlineStr"><is><t>BrookssGaming</t></is></c>
                               <c r="C2" t="inlineStr"><is><t>Gaming</t></is></c></row>
                    <row r="3"></row>
                    <row r="4"><c r="A4" t="inlineStr"><is><t>{YT_3}</t></is></c>
                               <c r="B4" t="inlineStr"><is><t>BrookssGaming</t></is></c>
                               <c r="C4" t="inlineStr"><is><t>Gaming</t></is></c></row>
                </sheetData></worksheet>""",
            )
        with (
            patch.object(youtube_import.subprocess, "run", side_effect=self._fake_yt_dlp),
            patch.object(youtube_import, "fetch_video_metadata", side_effect=self._fake_metadata),
        ):
            resp = self.api.post(
                BASE + "/acquire",
                headers={"X-ClipFlow-Import": "authorized"},
                data={"queue": "true", "youtube_approved": "true"},
                files={"file": ("sources.xlsx", data.getvalue())},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        rows = [json.loads(line) for line in resp.text.splitlines()]
        self.assertEqual([r["status"] for r in rows], ["queued", "queued", "queued"], rows)

    def test_4_three_day_inactivity_auto_sourcing_discovers_and_queues(self):
        # Register one initial YouTube video 48 hours ago (still inside 3-day window)
        reg = self.api.post(
            BASE + "/links",
            json={"links": [YT_1], "creator": "BrookssGaming", "niche": "Gaming"},
        )
        self.assertEqual(reg.status_code, 200)
        now = datetime.now(timezone.utc)
        entry = self.db.scalar(select(SourceEntry).where(SourceEntry.identity == "youtube:11111111111"))
        entry.created_at = now - timedelta(hours=48)
        self.db.commit()

        # Enable 3-day inactivity auto-sourcing via API
        put = self.api.put(
            BASE + "/auto-sourcing",
            json={
                "enabled": True,
                "inactivity_days": 3,
                "max_videos_per_run": 2,
                "auto_approve_youtube_download": True,
                "auto_queue_clipping": True,
            },
        )
        self.assertEqual(put.status_code, 200, put.text)
        self.assertEqual(put.json()["inactivity_days"], 3)

        # At 48 hours elapsed (< 72h), auto-sourcing MUST be blocked
        status_48h = self.api.get(BASE + "/auto-sourcing").json()
        self.assertFalse(status_48h["ready"])
        self.assertIn("recent_manual_source_activity", status_48h["blockers"])

        # Advance last manual paste to 73 hours ago (>= 3 days)
        entry.created_at = now - timedelta(hours=73)
        self.db.commit()

        status_73h = self.api.get(BASE + "/auto-sourcing").json()
        self.assertTrue(status_73h["ready"], status_73h)
        self.assertEqual(status_73h["blockers"], [])

        # Mock RSS feed returning one already-known video (11111111111) + one fresh unseen video (44444444444)
        sample_rss = f"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <yt:videoId>11111111111</yt:videoId>
            <title>Already Seen Video</title>
            <author><name>BrookssGaming</name></author>
            <published>2026-12-20T12:00:00+00:00</published>
          </entry>
          <entry>
            <yt:videoId>{YT_NEW}</yt:videoId>
            <title>Brand New Related Video</title>
            <author><name>BrookssGaming</name></author>
            <published>2026-12-23T12:00:00+00:00</published>
          </entry>
        </feed>"""

        class FakeResp:
            status_code = 200
            text = sample_rss

        parsed_rss = auto_sourcing_service.fetch_channel_rss(
            "UCr1RN0y4wq2UlujgYvvH4Fw", http_get=lambda *a, **kw: FakeResp()
        )
        self.assertEqual([v["video_id"] for v in parsed_rss], ["11111111111", YT_NEW])

        factory = sessionmaker(self.db.get_bind(), autoflush=False)
        workspace = self.db.get(Video, self.video_id).workspace_id

        # 1. Dry-run preview discovers only YT_NEW (11111111111 deduplicated)
        dry = auto_sourcing_service.run_auto_sourcing(
            factory,
            workspace,
            dry_run=True,
            now=now,
            metadata_fetcher=self._fake_metadata,
            rss_fetcher=lambda cid: parsed_rss,
            search_fetcher=lambda q: [],
        )
        self.assertEqual(dry["run"]["status"], "previewed", dry)
        self.assertEqual([v["video_id"] for v in dry["discovered_videos"]], [YT_NEW])
        self.assertEqual(dry["run"]["acquired_video_ids"], [])

        # 2. Execute run downloads YT_NEW, and queues clipping without granting rights.
        with (
            patch.object(youtube_import.subprocess, "run", side_effect=self._fake_yt_dlp),
            patch.object(youtube_import, "fetch_video_metadata", side_effect=self._fake_metadata),
        ):
            executed = auto_sourcing_service.run_auto_sourcing(
                factory,
                workspace,
                dry_run=False,
                now=now,
                metadata_fetcher=self._fake_metadata,
                rss_fetcher=lambda cid: parsed_rss,
                search_fetcher=lambda q: [],
            )
        self.assertEqual(executed["run"]["status"], "retrieved", executed)
        self.assertEqual(len(executed["run"]["acquired_video_ids"]), 1)
        self.assertEqual(len(executed["run"]["queued_job_ids"]), 1)

        # Verify DB audit trail & newly queued job + rights
        new_video_id = executed["run"]["acquired_video_ids"][0]
        new_job_id = executed["run"]["queued_job_ids"][0]
        self.assertIsNotNone(self.db.get(ProcessingJob, new_job_id))
        self.assertIsNone(
            self.db.scalar(
                select(ContentRightsEvidenceRecord).where(
                    ContentRightsEvidenceRecord.video_id == new_video_id
                )
            )
        )
        runs = self.db.scalars(select(AutoSourcingRun)).all()
        self.assertEqual(len(runs), 2)
