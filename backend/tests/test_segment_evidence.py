import unittest
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

import isolated_data
from app.models import ClipAsset, ProcessingJob, Video, Workspace
from app.services.pipeline_scoring_service import prior_segments, with_duplicate_evidence
from app.services.scoring_external_evidence import collect_external_evidence
from app.services.source_registry import register


class SegmentEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.db = isolated_data.scoring_session(self)
        self.video = self.db.scalar(select(Video))

    def test_only_exact_interval_yields_one_traceable_record(self):
        context = SimpleNamespace(prior_segments=prior_segments(self.db, self.video))
        self.assertEqual(len(context.prior_segments), 2)
        records = with_duplicate_evidence(context, 10, 55, None)
        result = collect_external_evidence(records)
        self.assertEqual(result.evidence_count, 1)
        self.assertEqual(result.evidence[0].reference, "prior-clip:" + context.prior_segments[0][2])
        for interval in ((10,54), (11,55), (56,100)):
            self.assertIsNone(with_duplicate_evidence(context, *interval, None))

    def test_ineligible_history(self):
        job = self.db.scalar(select(ProcessingJob))
        job.status = "running"
        self.assertFalse(prior_segments(self.db, self.video))
        job.status = "completed"
        job.attempt_count += 1
        self.assertFalse(prior_segments(self.db, self.video))
        job.attempt_count -= 1
        for clip in self.db.scalars(select(ClipAsset)):
            clip.quality_status = "failed"
        self.assertFalse(prior_segments(self.db, self.video))

    def test_identical_upload_never_crosses_workspace(self):
        other = Workspace(name="Other", slug="other")
        self.db.add(other)
        self.db.flush()
        def index(video):
            register(self.db, video.workspace_id, str(uuid4()), "upload", 1,
                     "sha256:"+"a"*64, video=video)
        index(self.video)
        for workspace, expected in ((other.id, 0), (self.video.workspace_id, 2)):
            copy = Video(workspace_id=workspace, original_filename="test.mp4",
                         stored_filename=str(uuid4())+".mp4", file_size_bytes=100)
            self.db.add(copy)
            self.db.flush()
            self.assertFalse(prior_segments(self.db, copy))
            index(copy)
            self.assertEqual(len(prior_segments(self.db, copy)), expected)
