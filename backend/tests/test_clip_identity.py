import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import datetime, timezone

from sqlalchemy import select
import isolated_data
from app.models import Candidate, ClipAsset, Workspace, ReviewDecision, Video, ProcessingJob
from app.services import autopilot_media_validation as media
from app.services.clip_identity import Catalogue, choose_distinct, duplicate_gate, grouped_page, compare_cuts
from app.services.clip_library_service import clip_query


class ClipIdentityTests(unittest.TestCase):
    def setUp(self):
        self.db = isolated_data.scoring_session(self)
        self.ws = self.db.scalar(select(Workspace.id))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(media, BACKEND_DIR=self.root,
                                         RESULTS_DIR=self.root / "storage/processing_results"))
        self.a, self.b = self.db.scalars(select(ClipAsset)).all()
        for clip in [self.a, self.b]:
            path = self.root / clip.clip_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * clip.file_size_bytes)

    def test_distinct_fills_remaining_slots(self):
        items = [dict(candidate_id=i, start=a, end=b) for i,(a,b) in
                 enumerate([(1,40), (50,70), (51,70), (80,100)])]
        selected, skipped = choose_distinct(items, 2, [(0, 40)])
        self.assertEqual(skipped, [0,2])
        self.assertEqual([c["candidate_id"] for c in selected], [1,3])

    def test_grouping_focus_changed_bytes_and_overlap(self):
        page = grouped_page(self.db, clip_query(), self.ws, 1, 10, self.b.id, False)
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["clips"][0]["clip_id"], self.b.id)
        self.assertEqual(page["clips"][0]["copies"][0]["clip_id"], self.a.id)
        self.assertEqual(page["duplicate_records"], 1)
        self.assertFalse(page["clips"][0]["rights_confirmed"])
        (self.root / self.b.clip_path).write_bytes(b"a"*self.b.file_size_bytes)
        self.assertEqual(Catalogue(self.db, self.ws).summary()["unique_media"], 2)
        self.assertEqual(compare_cuts(self.db, self.ws, self.a.id)["matches"][0]["percent"], 100)

    def test_unavailable_media_is_never_merged(self):
        (self.root / self.b.clip_path).unlink()
        summary = Catalogue(self.db, self.ws).summary()
        self.assertEqual(summary["unverified_media"], 1)
        self.assertEqual(summary["duplicate_records"], 0)

    def test_automation_and_conflicting_review(self):
        def gate(**kwargs):
            return duplicate_gate(self.db, self.a, self.ws, **kwargs)
        self.assertEqual(gate(automated=True), "duplicate_requires_human_review")
        self.b.review_status = "approved"
        self.assertTrue(gate(approving=True, reason="copy", confirmed=True))
        self.b.review_status = "rejected"
        self.db.commit()
        self.assertTrue(gate(approving=True))
        self.assertIsNone(gate(approving=True, confirmed=True, reason="Different audience"))
        self.assertTrue(gate())
        self.db.add(ReviewDecision(clip_asset_id=self.a.id, decision="approved", previous_status="pending_review",
                                   reviewer_type="human", reviewer_identifier=Catalogue(self.db, self.ws).reuse_identifier(self.a.id),
                                   reason="Reviewed prior rejection", created_at=datetime.now(timezone.utc)))
        self.db.commit()
        self.assertIsNone(gate())
        for clip in (self.a, self.b):
            (self.root / clip.clip_path).write_bytes(b"y" * clip.file_size_bytes)
        self.assertEqual(gate(), "reopen_and_confirm_intentional_reuse")

    def test_shared_media_warning_does_not_expose_peer(self):
        peer = Workspace(name="Other", slug="other")
        self.db.add(peer)
        self.db.flush()
        video = Video(workspace_id=peer.id, original_filename="private.mp4",
                      stored_filename="private.mp4", file_size_bytes=100)
        self.db.add(video)
        self.db.flush()
        job = ProcessingJob(video_id=video.id, status="completed", attempt_count=1)
        self.db.add(job)
        self.db.flush()
        candidate = self.db.get(Candidate, self.b.candidate_id)
        self.b.clip_path = self.b.clip_path.replace(candidate.processing_job_id, job.id)
        candidate.processing_job_id = job.id
        self.b.title = "Other workspace title"
        path = self.root / self.b.clip_path
        path.parent.mkdir(parents=True)
        path.write_bytes((self.root / self.a.clip_path).read_bytes())
        self.db.commit()
        query = clip_query().where(Video.workspace_id == self.ws)
        page = grouped_page(self.db, query, self.ws, 1, 20, self.b.id, False)
        self.assertEqual(page["total"], 1)
        self.assertTrue(page["clips"][0]["shared_media"])
        self.assertEqual(page["clips"][0]["copies"], [])
        self.assertNotIn(self.b.title, str(page))
        self.assertNotIn(self.b.id, str(page))
        self.assertTrue(duplicate_gate(self.db, self.a, self.ws, automated=True))
        from app.models import SourceEntry
        from app.services.editorial_learning import repeat_profile_count
        row = self.db.execute(query).one()
        self.assertEqual(repeat_profile_count(self.db, self.ws, row), 0)
        for source in (row[3], video):
            self.db.add(SourceEntry(workspace_id=source.workspace_id, video_id=source.id,
                method="upload", identity="sha256:"+"a"*64, batch_id="fixture", row_number=1,
                status="registered", detail="local fixture"))
        self.db.commit()
        self.assertEqual(repeat_profile_count(self.db, self.ws, row), 1)
        candidate.start_seconds += 90
        candidate.end_seconds += 90
        self.db.commit()
        self.assertEqual(repeat_profile_count(self.db, self.ws, row), 0)

    def test_three_rejections_and_reopening_adjust_preferences(self):
        from app.services.editorial_learning import review_patterns
        another = ClipAsset(candidate_id=self.a.candidate_id, version=7, title="Third",
            clip_path="fixture/third.mp4", duration_seconds=23, file_size_bytes=12, quality_status="passed")
        self.db.add(another)
        self.db.flush()
        for clip in (self.a,self.b,another):
            self.db.add(ReviewDecision(clip_asset_id=clip.id, decision="rejected",
                previous_status="pending_review", reviewer_type="human", reviewer_identifier="owner",
                reason="[Weak ending] [Weak ending] private text"))
        self.db.commit()
        pattern = review_patterns(self.db, self.ws)[0]
        self.assertEqual(pattern["count"], 3)
        self.assertTrue(pattern["active"])
        self.assertNotIn("private text", str(pattern))
        self.db.add(ReviewDecision(clip_asset_id=another.id,decision="reopened",previous_status="rejected",
            reviewer_type="human",reviewer_identifier="owner",reason="Check again"))
        self.db.commit()
        self.assertFalse(review_patterns(self.db, self.ws)[0]["active"])

    def test_schedule_can_reach_approval_21(self):
        for version in range(2, 23):
            self.db.add(ClipAsset(candidate_id=self.a.candidate_id, version=version,
                title=f"Approval {version}", clip_path=f"missing/{version}.mp4",
                file_size_bytes=version, duration_seconds=45, quality_status="passed",
                review_status="approved"))
        self.db.commit()
        query = clip_query().where(ClipAsset.review_status == "approved").order_by(ClipAsset.version)
        page = grouped_page(self.db, query, self.ws, 2, 20, None, True)
        self.assertEqual((page["total"], page["count"], page["total_pages"]), (21, 1, 2))
        self.assertEqual(page["clips"][0]["title"], "Approval 22")
        self.assertIn("media_unavailable", page["clips"][0]["handoff_blockers"])

    def test_missing_assessment_only_uses_local_model_once(self):
        import json
        import test_scoring_engine
        import test_scoring_input_service
        from app.services import rescore
        from app.services.scoring_contracts import SCORING_DIMENSIONS
        from app.models import ClipScore
        vid = self.db.scalar(select(Video.id))
        scoreless = self.db.scalar(select(ClipAsset).where(ClipAsset.id.not_in(
            select(ClipScore.clip_asset_id).where(ClipScore.scoring_stage == "final"))))
        source = test_scoring_input_service.ScoringInputServiceTests()
        source.setUp()
        scoreless.quality_report = source.report
        (self.root / (vid+".json")).write_text(json.dumps(dict(source.base["transcript_payload"],video_id=vid)))
        cid = scoreless.id
        self.db.commit()
        fixture = test_scoring_engine.ScoringEngineTests()
        fixture.setUp()
        def respond(data, **kwargs):
            self.assertIs(kwargs["client"], rescore.LOCAL_ONLY)
            return fixture.make_response(data, missing=SCORING_DIMENSIONS)
        with patch.object(rescore, "TRANSCRIPT_DIR", self.root), patch(
                "app.services.scoring_engine.request_ai_assessment", side_effect=respond) as model:
            self.assertTrue(rescore.recover_score(self.db, self.ws, cid)["changed"])
            self.assertFalse(rescore.recover_score(self.db, self.ws, cid)["changed"])
            self.assertEqual(model.call_count, 1)
        self.assertEqual(scoreless.review_status, "pending_review")

    def test_editorial_checks_are_advisory_and_validate_model_ids(self):
        from fastapi import HTTPException
        from app.services import editorial_checks as editorial
        report = editorial.caption_check([
            dict(text="Quick opening hook", start="0:00:00.0", end="0:00:00.3"),
            dict(text="Late", start="0:00:06.0", end="0:00:07.0")], 5)
        self.assertEqual((report["opening"], report["fast"], report["invalid"]), ("Quick opening hook", 1, 1))
        (self.root / self.b.clip_path).write_bytes(b"y"*self.b.file_size_bytes)
        with patch.object(editorial, "local_json_chat", return_value={"content":'{"matches":[0,0]}'}) as model:
            result = editorial.compare_stories(self.db, self.ws, self.a.id)
            self.assertEqual([m["clip_id"] for m in result["matches"]], [self.b.id])
            model.return_value = {"content":'{"matches":[-1]}'}
            with self.assertRaises(HTTPException):
                editorial.compare_stories(self.db, self.ws, self.a.id)
        self.assertEqual(self.a.review_status, "pending_review")
