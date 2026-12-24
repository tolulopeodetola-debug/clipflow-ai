"""B01 landscape media QA + R12 backup/restore verification drills."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import cv2

import isolated_data
from app.services import caption_service, clip_renderer, quality_control
from app.services.platform_preflight import preflight_clip
from scripts.backup_restore_drill import run_drill


def _moov_before_mdat(path: Path) -> bool:
    """Verify MP4 fast-start atom ordering (moov precedes mdat)."""
    data = path.read_bytes()
    moov = data.find(b"moov")
    mdat = data.find(b"mdat")
    return moov != -1 and mdat != -1 and moov < mdat


class V1ReadinessDrillTests(unittest.TestCase):
    def test_landscape_1080p_render_qc_faststart_and_six_platform_preflight(self):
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

        video_id = str(uuid4())
        clip_id = f"{video_id}_landscape_1"
        src = uploads / f"{video_id}.mp4"
        # Realistic 16:9 1920x1080 30fps video with non-silent 440Hz audio so all 14 QC checks pass
        subprocess.run(
            [
                clip_renderer.get_ffmpeg_binary(),
                "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=14",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=14",
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                str(src),
            ],
            check=True,
            timeout=60,
        )
        (root / f"{video_id}.json").write_text(
            json.dumps({
                "video_duration_seconds": 14.0,
                "candidates": [
                    {"candidate_id": clip_id, "title": "Landscape Demo Hook", "start": 1.0, "end": 13.0}
                ],
            })
        )
        (words / f"{video_id}.json").write_text(
            json.dumps({
                "words": [
                    {"text": "ClipFlow", "start": 1.2, "end": 2.0},
                    {"text": "preserves", "start": 2.1, "end": 3.2},
                    {"text": "landscape", "start": 3.4, "end": 4.5},
                    {"text": "framing", "start": 6.0, "end": 7.5},
                    {"text": "cleanly.", "start": 8.0, "end": 10.0},
                ]
            })
        )

        with patch.object(clip_renderer, "workspace_watermark", return_value="@ClipFlowDemo"):
            rendered = clip_renderer.render_clip(video_id, clip_id)

        out_path = Path(rendered["clip_path"])
        self.assertTrue(out_path.is_file())
        self.assertTrue(_moov_before_mdat(out_path), "Expected fast-start MP4 (moov before mdat)")

        # Check frame geometry: 720x1280 output with black pillar/letterbox bars above/below 720x404
        cap = cv2.VideoCapture(str(out_path))
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, 2000)
            ok, frame = cap.read()
        finally:
            cap.release()
        self.assertTrue(ok)
        self.assertEqual(frame.shape[:2], (1280, 720))
        # Top bar (below watermark row y=200..350) is pure black; center band (y=440..840) has active testsrc2 content
        self.assertLess(float(frame[250:350, :, :].mean()), 5.0)
        self.assertGreater(float(frame[500:780, :, :].mean()), 30.0)

        # All 14 automated QC checks must pass cleanly
        qc = quality_control.run_quality_control(
            out_path,
            caption_path=Path(rendered["captions"]["caption_file"]),
        )
        self.assertEqual(qc["status"], "passed", qc)
        self.assertEqual(qc["summary"]["passed_checks"], 14, qc)

        # Universal preflight passes across ALL 6 V1 platforms
        for platform in (
            "YouTube Shorts",
            "Instagram Reels",
            "Facebook Reels",
            "TikTok",
            "X",
            "Threads",
        ):
            pf = preflight_clip(platform, out_path, title="Landscape Demo Hook", description="Demo")
            self.assertTrue(pf["all_passed"], f"{platform} preflight failed: {pf}")

    def test_coordinated_backup_and_restore_drill(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_copy = tmp / "clipflow.db"
        isolated_data.copy_fixture(self, db_copy, revision="head")
        storage = tmp / "storage"
        (storage / "uploads").mkdir(parents=True)
        (storage / "uploads" / "sample.mp4").write_bytes(b"verified-media-bytes")
        (storage / "database_backups").mkdir(parents=True)
        (storage / "database_backups" / "ignored.sqlite3").write_bytes(b"ignored")

        report = run_drill(db_copy, storage)
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["integrity_check"], ["ok"])
        self.assertEqual(report["foreign_key_violations"], 0)
        self.assertEqual(report["alembic_revision"], report["expected_revision"])
        self.assertEqual(report["storage_files_verified"], 1)
        self.assertEqual(report["storage_checksum_mismatches"], 0)
