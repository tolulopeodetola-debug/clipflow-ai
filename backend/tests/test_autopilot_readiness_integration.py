import unittest
from pathlib import Path
from app.workers.autopilot_worker import run_worker

from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select, inspect
from sqlalchemy.orm import sessionmaker
from app.services.autopilot_handoff_service import create_publishing_handoff, run_handoff_batch

import test_autopilot_approval_service as fixtures

from app.models import (
    ClipAsset,
    Video,
    AutopilotPolicy,
    AutopilotEvent,
    ReviewDecision,
    PublishingHandoff,
    ContentRightsEvidenceRecord,
)

from app.db.session import engine as live_engine

from app.services.clip_library_service import clip_query

from app.services.autopilot_readiness_service import (
    evaluate_database_readiness,
)

from app.services.autopilot_eligibility_service import (
    AutopilotEligibilityNotFoundError,
)

from app.services.autopilot_readiness_contracts import (
    AutopilotReadinessError,
)


class TestAutopilotReadinessIntegration(unittest.TestCase):

    base = fixtures.TestAutopilotApprovalService

    make_policy = base.make_policy
    prepare_eligible_score = base.prepare_eligible_score
    enroll = base.enroll
    count = base.count
    lifecycle = base.lifecycle
    latest_event = base.latest_event
    prepare = base.prepare
    review = base.review
    assert_review_status = base.assert_review_status
    hold_operation = base.hold_operation
    prepare_deadline = base.prepare_deadline
    automatic_approval = base.automatic_approval

    def setUp(self):

        self.base.setUp(self)

        bind = self.db.get_bind()

        self.assertNotEqual(
            bind.url,
            live_engine.url,
            "Refusing to modify live database.",
        )

        PublishingHandoff.__table__.create(
            bind=bind,
            checkfirst=True,
        )

        ContentRightsEvidenceRecord.__table__.create(
            bind=bind,
            checkfirst=True,
        )

        self.assertTrue(
            inspect(bind).has_table(
                "content_rights_evidence"
            )
        )

        row = self.db.execute(
            clip_query().where(
                ClipAsset.id == self.clip.id,
                Video.workspace_id == self.workspace.id,
            )
        ).one_or_none()

        self.assertIsNotNone(row)

        clip, candidate, job, video = row

        self.assertEqual(
            clip.id,
            self.clip.id,
        )

        self.video_id = video.id

        self.db.commit()

    def add_rights(self, **changes):

        now = datetime.now(timezone.utc)

        payload = {
            "id": str(uuid4()),
            "workspace_id": self.workspace.id,
            "video_id": self.video_id,
            "basis": "owned",
            "evidence_reference": (
                "synthetic-readiness-test-only"
            ),
            "verified_by": "test-verifier",
            "verified_at": now - timedelta(days=1),
            "valid_from": now - timedelta(days=2),
            "expires_at": now + timedelta(days=30),
            "editing_allowed": True,
            "redistribution_allowed": True,
            "commercial_use_allowed": True,
            "revoked": False,
            "revoked_at": None,
            "revocation_reason": None,
            "created_at": now,
        }

        payload.update(changes)

        record = ContentRightsEvidenceRecord(
            **payload
        )

        self.db.add(record)

        self.db.commit()

        return record

    def evaluate(self, **changes):

        parameters = {
            "workspace_id": self.workspace.id,
            "clip_asset_id": self.clip.id,
        }

        parameters.update(changes)

        return evaluate_database_readiness(
            self.db,
            **parameters,
        )

    def prepare_approved(self, rights=True):

        self.prepare()

        self.review("approve")

        if rights:

            self.add_rights()

        self.db.expire_all()

    def assert_gate_blocked(self, gate):

        result = self.evaluate()

        payload = result.to_dict()

        self.assertFalse(
            result.ready,
            payload,
        )

        self.assertIs(
            payload["checks"][gate],
            False,
            payload,
        )

        self.assertIs(
            payload["publishing_authorized"],
            False,
        )

        self.assertEqual(
            self.count(PublishingHandoff),
            0,
        )

        return result

    def assert_ready(self, result):

        payload = result.to_dict()

        self.assertTrue(
            result.ready,
            payload,
        )

        self.assertEqual(
            len(payload["checks"]),
            16,
        )

        self.assertTrue(
            all(payload["checks"].values()),
            payload,
        )

        self.assertEqual(
            result.blockers,
            (),
        )

        self.assertIs(
            payload["publishing_authorized"],
            False,
        )

        self.assertIs(
            payload["handoff_created"],
            False,
        )

        self.assertEqual(
            self.count(PublishingHandoff),
            0,
        )

    def update_configuration(self, **changes):

        policy = self.db.get(
            AutopilotPolicy,
            self.lifecycle().policy_id,
        )

        configuration = dict(
            policy.configuration
        )

        configuration.update(changes)

        policy.configuration = configuration

        self.db.commit()

    def test_01_human_approval_all_gates_pass(self):

        self.prepare_approved()

        result = self.evaluate()

        self.assert_ready(result)

        self.assertEqual(
            result.approval_provenance.approval_origin,
            "human",
        )

    def test_02_automatic_approval_all_gates_pass(self):

        deadline = self.prepare_deadline()

        self.automatic_approval(deadline)

        # The approval fixture simulates a future deadline.
        # Evaluate after that simulated approval time.

        evaluation_time = deadline + timedelta(
            seconds=1
        )

        with patch(
            "app.services.autopilot_readiness_service.datetime"
        ) as clock:

            clock.now.return_value = evaluation_time

            result = self.evaluate()

        self.assert_ready(result)

        self.assertEqual(
            result.approval_provenance.approval_origin,
            "automation",
        )

    def test_03_missing_rights_blocks_handoff(self):

        self.prepare_approved(rights=False)

        result = self.assert_gate_blocked(
            "content_rights_confirmed"
        )

        self.assertIn(
            "authorization_evidence_missing",
            result.diagnostics,
        )

    def test_04_unknown_rights_blocks_handoff(self):

        self.prepare_approved(rights=False)

        self.add_rights(basis="unknown")

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_05_expired_rights_blocks_handoff(self):

        self.prepare_approved(rights=False)

        self.add_rights(
            expires_at=(
                datetime.now(timezone.utc)
                - timedelta(seconds=1)
            )
        )

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_06_revoked_rights_blocks_handoff(self):

        self.prepare_approved()

        record = self.db.scalars(
            select(ContentRightsEvidenceRecord)
        ).one()

        record.revoked = True

        record.revoked_at = datetime.now(
            timezone.utc
        )

        record.revocation_reason = (
            "Synthetic revocation"
        )

        self.db.commit()

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_07_editing_permission_required(self):

        self.prepare_approved(rights=False)

        self.add_rights(
            editing_allowed=False
        )

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_08_redistribution_permission_required(self):

        self.prepare_approved(rights=False)

        self.add_rights(
            redistribution_allowed=False
        )

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_09_commercial_permission_required(self):

        self.prepare_approved(rights=False)

        self.add_rights(
            commercial_use_allowed=False
        )

        self.assert_gate_blocked(
            "content_rights_confirmed"
        )

    def test_10_pending_review_blocks_handoff(self):

        self.prepare()

        self.add_rights()

        self.assert_gate_blocked(
            "review_approved"
        )

    def test_11_rejected_clip_blocks_handoff(self):

        self.prepare()

        self.review("reject")

        self.add_rights()

        self.assert_gate_blocked(
            "review_approved"
        )

    def test_12_human_hold_blocks_handoff(self):

        self.prepare_approved()

        self.hold_operation()

        self.assert_gate_blocked(
            "human_hold_clear"
        )

    def test_13_approved_release_restores_readiness(self):

        self.prepare_approved()

        self.hold_operation()

        self.assert_gate_blocked(
            "human_hold_clear"
        )

        self.hold_operation("release")

        self.assert_ready(
            self.evaluate()
        )

    def test_14_missing_approval_event_blocks_handoff(self):

        self.prepare_approved()

        event = self.latest_event()

        self.db.delete(event)

        self.db.commit()

        self.assert_gate_blocked(
            "approval_provenance_confirmed"
        )

    def test_15_invalid_approval_link_blocks_handoff(self):

        self.prepare_approved()

        event = self.latest_event()

        metadata = dict(
            event.event_metadata
        )

        metadata["review_decision_id"] = str(
            uuid4()
        )

        event.event_metadata = metadata

        self.db.commit()

        self.assert_gate_blocked(
            "approval_provenance_confirmed"
        )

    def test_16_inactive_policy_blocks_handoff(self):

        self.prepare_approved()

        policy = self.db.get(
            AutopilotPolicy,
            self.lifecycle().policy_id,
        )

        policy.is_active = False

        self.db.commit()

        self.assert_gate_blocked(
            "policy_active"
        )

    def test_17_disabled_autopilot_blocks_handoff(self):

        self.prepare_approved()

        self.update_configuration(
            enabled=False
        )

        self.assert_gate_blocked(
            "autopilot_enabled"
        )

    def test_18_disabled_automatic_handoff(self):

        self.prepare_approved()

        self.update_configuration(
            automatic_queue_handoff_enabled=False
        )

        self.assert_gate_blocked(
            "automatic_handoff_enabled"
        )

    def test_19_invalid_metadata_blocks_handoff(self):

        self.prepare_approved()

        self.clip.title = "   "

        self.db.commit()

        self.assert_gate_blocked(
            "metadata_valid"
        )

    def test_20_invalid_final_score_blocks_handoff(self):

        self.prepare_approved()

        self.score.evidence = {
            "invalid": True,
        }

        self.db.commit()

        self.assert_gate_blocked(
            "score_validation_passed"
        )

    def test_21_invalid_media_size_blocks_handoff(self):

        self.prepare_approved()

        self.clip.file_size_bytes += 1

        self.db.commit()

        self.assert_gate_blocked(
            "media_validation_passed"
        )

    def test_22_cross_workspace_access_rejected(self):

        self.prepare_approved()

        with self.assertRaises(
            AutopilotEligibilityNotFoundError
        ):

            self.evaluate(
                workspace_id=str(uuid4())
            )

    def test_23_missing_clip_rejected(self):

        with self.assertRaises(
            AutopilotEligibilityNotFoundError
        ):

            self.evaluate(
                clip_asset_id=str(uuid4())
            )

    def test_24_dirty_session_rejected(self):

        self.prepare_approved()

        workspace_id = self.workspace.id
        clip_asset_id = self.clip.id

        original_title = self.clip.title

        self.assertFalse(self.db.dirty)

        try:

            with self.db.no_autoflush:

                self.clip.title = "Uncommitted change"

                self.assertIn(
                    self.clip,
                    self.db.dirty,
                )

                self.assertTrue(
                    self.db.is_modified(self.clip)
                )

                with self.assertRaises(
                    AutopilotReadinessError
                ):

                    evaluate_database_readiness(
                        self.db,
                        workspace_id=workspace_id,
                        clip_asset_id=clip_asset_id,
                    )

                self.assertIn(
                    self.clip,
                    self.db.dirty,
                )

        finally:

            self.db.rollback()

        self.assertEqual(
            self.clip.title,
            original_title,
        )

        self.assertFalse(self.db.dirty)

    def test_25_readiness_does_not_modify_records(self):

        self.prepare_approved()

        models = (
            ReviewDecision,
            AutopilotEvent,
            ContentRightsEvidenceRecord,
            PublishingHandoff,
        )

        before = {
            model.__tablename__: self.count(model)
            for model in models
        }

        version = self.lifecycle().state_version

        for _ in range(3):

            self.assert_ready(
                self.evaluate()
            )

        after = {
            model.__tablename__: self.count(model)
            for model in models
        }

        self.assertEqual(before, after)

        self.assertEqual(
            self.lifecycle().state_version,
            version,
        )

        self.assertFalse(self.db.new)
        self.assertFalse(self.db.dirty)
        self.assertFalse(self.db.deleted)

    def test_26_readiness_snapshot_identity(self):

        self.prepare_approved()

        result = self.evaluate()

        self.assert_ready(result)

        payload = result.to_dict()

        self.assertEqual(
            payload["workspace_id"],
            self.workspace.id,
        )

        self.assertEqual(
            payload["clip_asset_id"],
            self.clip.id,
        )

        self.assertEqual(
            payload["video_id"],
            self.video_id,
        )

        self.assertEqual(
            payload["lifecycle_id"],
            self.lifecycle().id,
        )

        self.assertEqual(
            payload["policy_id"],
            self.lifecycle().policy_id,
        )

        self.assertEqual(
            payload["score_id"],
            self.score.id,
        )

        self.assertTrue(
            payload["approval_provenance"]
        )

        self.assertTrue(
            payload["content_rights"]
        )

        self.assertEqual(
            payload["platform_validation"],
            "not_performed",
        )


    def batch(self, dry_run=False):
        self.db.commit()
        return run_handoff_batch(sessionmaker(self.engine), limit=5, dry_run=dry_run)

    def test_handoff_batch_limits_work_to_selected_profile(self):
        self.prepare_approved()
        self.db.commit()
        factory = sessionmaker(self.engine)
        other = run_handoff_batch(factory, workspace_id=str(uuid4()), limit=1, dry_run=False)
        self.assertEqual(other["queued"], 0)
        self.assertEqual(self.count(PublishingHandoff), 0)
        own = run_handoff_batch(factory, workspace_id=self.workspace.id, limit=1, dry_run=True)
        self.assertEqual(own["planned"], 1)

    def test_paused_profile_blocks_new_delivery_claim(self):
        from app.models import ContentProfile
        from app.services.delivery_journal import claim, DeliveryBlocked, latest
        args = self.due_plan()
        self.db.add(ContentProfile(workspace_id=args[1], status="paused"))
        self.db.commit()
        with self.assertRaisesRegex(DeliveryBlocked, "paused"):
            claim(*args, lambda db, plan: self.fail("authorization reached"))
        self.assertIsNone(latest(self.db, args[2]))

    def test_handoff_dry_run_and_replay(self):
        self.prepare_approved()
        self.assertEqual(self.batch(True)["planned"], 1)
        self.assertEqual(self.count(PublishingHandoff), 0)
        self.assertEqual(self.batch()["queued"], 1)
        self.assertEqual(self.batch()["queued"], 0)
        with sessionmaker(self.engine)() as session:
            replay = create_publishing_handoff(
                session, workspace_id=self.workspace.id, clip_asset_id=self.clip.id
            )
        self.assertFalse(replay["changed"])
        self.assertFalse(replay["publishing_authorized"])
        self.assertEqual(self.count(PublishingHandoff), 1)

    def test_deadline_to_internal_queue(self):
        deadline = self.prepare_deadline()
        self.automatic_approval(deadline)
        with patch("app.services.autopilot_readiness_service.datetime") as clock:
            clock.now.return_value = deadline + timedelta(seconds=1)
            self.assertEqual(self.batch()["queued"], 1)
        self.assertEqual(self.count(PublishingHandoff), 1)

    def test_worker_recovers_manual_approval_with_auto_approval_off(self):
        self.prepare_approved()
        self.update_configuration(automatic_approval_enabled=False, human_review_required=True)
        factory = sessionmaker(self.engine)
        self.db.commit()
        with patch("app.workers.autopilot_worker.SessionLocal", factory), patch(
            "app.services.autopilot_cycle_service.SessionLocal", factory
        ):
            options = dict(once=True, initialize=lambda: None, dispose=lambda: None,
                           lock_path=Path(self.temp_dir.name) / "worker.lock")
            self.assertEqual(run_worker(**options)["handoffs_planned"], 1)
            self.assertEqual(self.count(PublishingHandoff), 0)
            self.db.commit()
            self.assertEqual(run_worker(**options, dry_run=False)["handoffs_queued"], 1)
            self.assertEqual(run_worker(**options, dry_run=False)["handoffs_queued"], 0)
        self.assertEqual(self.count(PublishingHandoff), 1)

    def test_revocation_between_approval_and_handoff(self):
        deadline = self.prepare_deadline()
        self.automatic_approval(deadline)
        record = self.db.scalars(select(ContentRightsEvidenceRecord)).one()
        record.revoked = True
        record.revoked_at = deadline + timedelta(seconds=1)
        record.revocation_reason = "Synthetic revocation"
        with patch("app.services.autopilot_readiness_service.datetime") as clock:
            clock.now.return_value = deadline + timedelta(seconds=2)
            self.assertEqual(self.batch()["blocked"], 1)
        self.assertEqual(self.count(PublishingHandoff), 0)

    def test_handoff_failure_rolls_back_both_events(self):
        self.prepare_approved()
        before = self.count(AutopilotEvent)
        with patch("app.services.autopilot_handoff_service.verify_existing_handoff",
                   side_effect=RuntimeError("Synthetic write failure")):
            with self.assertRaises(RuntimeError):
                self.batch()
        self.db.expire_all()
        self.assertEqual(self.count(AutopilotEvent), before)
        self.assertEqual(self.count(PublishingHandoff), 0)
        self.assertEqual(self.lifecycle().state, "approved")
        self.assertEqual(self.batch()["queued"], 1)

    def test_withdrawn_scoring_observation_blocks_handoff(self):
        from app.models import SourceObservation
        self.prepare_approved()
        now = datetime.now(timezone.utc)
        row = SourceObservation(id=str(uuid4()), video_id=self.video_id, kind="trend_data",
                                version=1, citation="Synthetic report", description="Synthetic trend",
                                observed_at=now, recorded_at=now, expires_at=now+timedelta(days=1))
        self.db.add(row)
        self.score.evidence = {**self.score.evidence, "observation_references":["observation:"+row.id]}
        self.assertEqual(self.batch(True)["planned"], 1)
        row.withdrawn_at = datetime.now(timezone.utc)
        self.assertEqual(self.batch()["blocked"], 1)
        self.assertEqual(self.count(PublishingHandoff), 0)

    def due_plan(self, platform="X"):
        from app.api.distribution import Profile, Slot, add_profile, calendar, plan
        from app.models import ExportPlan
        self.workspace.slug = "default"
        self.db.commit()
        self.prepare_approved()
        self.assertEqual(self.batch()["queued"], 1)
        self.db.commit()
        account = add_profile(Profile(platform=platform, handle="test", timezone_name="UTC",
                                      daily_limit=2, spacing_minutes=60), self.db)
        handoff = calendar(self.db)["handoffs"][0]
        self.db.commit()
        slot = Slot(destination_id=account["id"], handoff_id=handoff["id"],
                    planned_at=datetime.now(timezone.utc) + timedelta(hours=1))
        pid = plan(slot, self.db)["id"]
        from isolated_data import seed_panel
        from app.services import autopilot_media_validation
        seed_panel(self.db,self.workspace.id,self.clip,
                   autopilot_media_validation.BACKEND_DIR/self.clip.clip_path,platform)
        self.db.get(ExportPlan, pid).planned_at = datetime.now(timezone.utc)
        self.db.commit()
        return sessionmaker(self.engine), self.workspace.id, pid

    def test_manual_state_parity_and_reported_post_recovery(self):
        from app.api import distribution as d
        from app.services import (autopilot_media_validation as media, clip_delivery_service as export,
                                  clip_library_service as library, media_hosting)
        from app.services.replenishment_service import evaluate_refill
        from app.services.portfolio_metrics import export_progress
        from fastapi import HTTPException
        factory, workspace, pid = self.due_plan("Instagram Reels")
        self.enterContext(patch.object(export, "SessionLocal", factory))
        self.enterContext(patch.multiple(library, SessionLocal=factory, RESULTS_DIR=media.RESULTS_DIR,
                                         BACKEND_DIR=media.BACKEND_DIR))
        self.enterContext(patch("app.services.provider_registry.live_publishing_enabled",return_value=True))
        self.enterContext(patch.object(media_hosting, "media_hosting_configured", return_value=True))
        upload = self.enterContext(patch.object(media_hosting,"stage_clip_media"))
        for state in ("manual","confirmed_unpublished","suspended","awaiting_approval","reported_posted"):
            with self.subTest(state=state):
                if state != "manual":
                    with factory() as db:
                        stamp = d.calendar(db)["plans"][0]["updated_at"]
                    extra = dict(post_url="https://www.instagram.com/reel/example/",
                                 published_at=datetime.now(timezone.utc)) if state == "reported_posted" else {}
                    with factory() as db:
                        d.record_decision(pid, d.PlanChange(state=state, expected_updated_at=stamp,
                                          reason="Checked fixture", **extra), db)
                with factory() as db:
                    plan = d.calendar(db)["plans"][0]
                    allowed = state == "confirmed_unpublished"
                    self.assertEqual(export.get_publishing_readiness(self.clip.id)["export_ready"], allowed)
                    self.assertEqual(not plan["manual_blocker"], allowed)
                    if allowed:
                        self.assertEqual(d.download(pid, db).path, export.get_download_asset(self.clip.id)["path"])
                        continue
                    with self.assertRaises(HTTPException):
                        export.get_download_asset(self.clip.id)
                    with self.assertRaises(HTTPException):
                        d.download(pid, db)
                with factory() as db, self.assertRaises(HTTPException):
                    d.stage_plan_media(pid, d.StageRequest(confirm_upload=True, expected_updated_at=plan["updated_at"]), db)
                upload.assert_not_called()
        with factory() as db:
            blockers = evaluate_refill(db,workspace)["blockers"]
            self.assertIn("owner_report_unverified",blockers)
            self.assertNotIn("export_plans_pending",blockers)
            self.assertNotIn("handoffs_unreconciled",blockers)
            self.assertEqual(export_progress(db,workspace,datetime.now(timezone.utc))["planned_exports_count"],0)

    def test_staging_receipt_bound_to_upload_and_plan(self):
        import os
        import httpx
        from app.api import distribution as d
        from app.services import media_hosting as host
        from app.services.staging import staged_url
        from app.services.delivery_journal import DeliveryBlocked
        from app.models import ExportPlan, StagedMedia
        from fastapi import HTTPException
        factory, workspace, pid = self.due_plan("Threads")
        with factory() as db:
            stamp = d.calendar(db)["plans"][0]["updated_at"]
        with factory() as db:
            checked = d.record_decision(pid, d.PlanChange(state="confirmed_unpublished",
                expected_updated_at=stamp,reason="Checked fixture"),db)
        body = d.StageRequest(confirm_upload=True,expected_updated_at=checked["updated_at"])
        self.enterContext(patch.dict(os.environ, GLOBAL_DRY_RUN="true", CLIPFLOW_LIVE_PUBLISHING_ENABLED="1",
            CLIPFLOW_MEDIA_HOST_ENDPOINT="https://storage.example.com", CLIPFLOW_MEDIA_HOST_BUCKET="fixtures",
            CLIPFLOW_MEDIA_HOST_ACCESS_KEY="fixture", CLIPFLOW_MEDIA_HOST_SECRET_KEY="fixture",
            CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL="", CLIPFLOW_META_MEDIA_BASE_URL="https://wrong.example.com"))
        transport = self.enterContext(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))))
        send = host.stage_clip_media
        uploaded = []
        def fake(*args, **kwargs):
            result = send(*args, **kwargs, http=transport)
            uploaded.append(result)
            return result
        self.enterContext(patch.object(host,"stage_clip_media",side_effect=fake))
        with factory() as db, self.assertRaises(HTTPException):
            d.stage_plan_media(pid,body,db)
        with patch.dict(os.environ,GLOBAL_DRY_RUN="false"):
            with factory() as db, self.assertRaises(HTTPException):
                d.stage_plan_media(pid,body.model_copy(update={"confirm_upload":False}),db)
            self.assertFalse(uploaded)
            with factory() as db:
                receipt = d.stage_plan_media(pid,body,db)
            self.assertNotIn("media_url",receipt)
            with factory() as db, self.assertRaises(HTTPException):
                d.stage_plan_media(pid,body,db)
            self.assertEqual(len(uploaded),1)
            with factory() as db:
                plan = db.get(ExportPlan,pid)
                digest = receipt["media_sha256"]
                self.assertEqual(staged_url(db,plan,digest),uploaded[0]["media_url"])
                preview = d.approval_preview(pid,d.ApprovalPreview(),db)
                self.assertNotIn("X-Amz",str(preview))
                self.assertEqual(preview["location_hash"],db.get(StagedMedia,pid).location_hash)
                with self.assertRaises(DeliveryBlocked):
                    staged_url(db,plan,"0"*64)
                with patch.dict(os.environ,CLIPFLOW_MEDIA_HOST_BUCKET="changed"), self.assertRaises(DeliveryBlocked):
                    staged_url(db,plan,digest)
                plan.planned_at += timedelta(minutes=5)
                with self.assertRaises(DeliveryBlocked):
                    staged_url(db,plan,digest)
                db.rollback()
                db.get(StagedMedia,pid).expires_at = datetime.now(timezone.utc)
                with self.assertRaises(DeliveryBlocked):
                    staged_url(db,plan,digest)

            from app.models import DestinationConnection
            from app.services.provider_registry import dispatch_plan
            with factory.begin() as db:
                plan = db.get(ExportPlan,pid)
                db.add(DestinationConnection(workspace_id=workspace, destination_id=plan.destination_id,
                    platform="Threads",status="connected",external_account_id="123456789"))
            with factory() as db:
                stamp = d.calendar(db)["plans"][0]["updated_at"]
                snapshot = d.approval_preview(pid,d.ApprovalPreview(),db)
            with factory() as db:
                grant = d.record_decision(pid,d.PlanChange(state="automatic",expected_updated_at=stamp,
                    reason="Synthetic approval", confirm_automatic=True, fingerprint=snapshot["fingerprint"]),db)
            with patch("app.services.provider_registry.submit") as submit:
                dispatch_plan(factory,workspace,pid,expected_decision_id=grant["id"],http=transport,store=object())
                adapter, authorize = submit.call_args.args[-2:]
                self.assertEqual(adapter.upload.public_media_url,uploaded[0]["media_url"])
                with factory() as db:
                    self.assertTrue(authorize(db,db.get(ExportPlan,pid)))
                    db.get(StagedMedia,pid).expires_at = datetime.now(timezone.utc)
                    with self.assertRaises(DeliveryBlocked):
                        authorize(db,db.get(ExportPlan,pid))

    def test_abandoned_plan_releases_unused_handoff(self):
        from app.api.distribution import calendar, PlanChange, record_decision, withdraw_handoff, Withdrawal
        from fastapi import HTTPException
        factory, _, pid = self.due_plan()
        with factory() as db:
            row = calendar(db)["plans"][0]
        with factory() as db, self.assertRaises(HTTPException):
            record_decision(pid,PlanChange(state="abandoned",reason="Not checked",
                expected_updated_at=row["updated_at"]),db)
        with factory() as db:
            checked = record_decision(pid,PlanChange(state="confirmed_unpublished",reason="Checked fixture",
                expected_updated_at=row["updated_at"]),db)
        with factory() as db:
            record_decision(pid,PlanChange(state="abandoned",reason="Discard plan",
                expected_updated_at=checked["updated_at"]),db)
        with factory() as db:
            result = calendar(db)
            self.assertEqual(result["plans"][0]["status"],"cancelled")
            self.assertTrue(result["handoffs"][0]["can_withdraw"])
        with factory() as db:
            self.assertTrue(withdraw_handoff(row["handoff_id"], Withdrawal(reason="Revise the cut",
                confirmed_unpublished=True),db)["changed"])

    def test_manual_report_closes_plan_without_fabricating_metrics(self):
        from app.api.distribution import calendar, PlanChange, record_decision, cancel, Cancel, download
        from app.services.portfolio_metrics import export_progress
        from app.models import DeliveryEvent
        from fastapi import HTTPException
        factory, workspace, pid = self.due_plan()
        with factory() as db:
            row = calendar(db)["plans"][0]
            self.assertEqual(row["delivery_mode"], "manual")
        with factory() as db, self.assertRaises(HTTPException):
            cancel(pid, Cancel(expected_updated_at=row["updated_at"]), db)
        with factory() as db:
            change = PlanChange(state="reported_posted", expected_updated_at=row["updated_at"],
                reason="Checked destination", published_at=datetime.now(timezone.utc),
                post_url="https://x.com/test/status/123?ref=test")
            record_decision(pid, change, db)
        with factory() as db:
            plan = calendar(db)["plans"][0]
            self.assertEqual(plan["decision_history"][0]["post_url"],"https://x.com/test/status/123")
            self.assertEqual(plan["delivery_mode"], "reported_posted")
            self.assertEqual(export_progress(db,workspace,datetime.now(timezone.utc))["overdue_exports"],0)
            self.assertIsNone(db.scalar(select(DeliveryEvent)))
            with self.assertRaises(HTTPException):
                download(pid,db)
        with factory() as db, self.assertRaises(HTTPException):
            cancel(pid, Cancel(expected_updated_at=plan["updated_at"]), db)

    def test_automatic_youtube_requires_exact_current_preview(self):
        from app.api.distribution import calendar, PlanChange, record_decision, approval_preview, ApprovalPreview
        from app.models import ExportPlan, DestinationConnection
        from app.services.delivery_journal import DeliveryBlocked
        from app.services.provider_registry import dispatch_plan
        from app.services.plan_decisions import approved_snapshot
        from fastapi import HTTPException
        factory, workspace, pid = self.due_plan("YouTube Shorts")
        with factory.begin() as db:
            plan = db.get(ExportPlan,pid)
            db.add(DestinationConnection(workspace_id=workspace,destination_id=plan.destination_id,
                platform="YouTube Shorts",status="connected",external_account_id="UC"+"a"*22))
        with factory() as db:
            row = calendar(db)["plans"][0]
            options = dict(privacy="unlisted", made_for_kids=True, synthetic_media=True)
            snapshot = approval_preview(pid,ApprovalPreview(settings=options),db)
        with factory() as db:
            checked = record_decision(pid,PlanChange(state="confirmed_unpublished",reason="Fixture account checked",
                expected_updated_at=row["updated_at"]),db)
        change = PlanChange(state="automatic",reason="Fixture only",confirm_automatic=True,
            fingerprint=snapshot["fingerprint"], settings=options, expected_updated_at=checked["updated_at"])
        with patch("app.services.provider_registry.live_publishing_enabled",return_value=False), factory() as db:
            with self.assertRaises(HTTPException):
                record_decision(pid,change,db)
        with patch("app.services.provider_registry.live_publishing_enabled",return_value=True):
            with factory() as db, self.assertRaises(HTTPException):
                altered = change.model_copy(deep=True)
                altered.settings.synthetic_media = False
                record_decision(pid,altered,db)
            with factory() as db:
                grant = record_decision(pid,change,db)
                from app.workers.delivery_worker import run_delivery_cycle
                from datetime import datetime, timedelta, timezone
                expired = run_delivery_cycle(factory,workspace,now=datetime.now(timezone.utc)+timedelta(minutes=31))
                self.assertEqual(expired["due_plans"], [])
            with patch("app.services.provider_registry.YouTubeAccount"), patch("app.services.provider_registry.submit") as submit:
                dispatch_plan(factory,workspace,pid,expected_decision_id=grant["id"],http=object(),store=object())
                adapter, authorize = submit.call_args.args[-2:]
                actual = adapter.upload.metadata()["status"]
                self.assertEqual(actual, dict(privacyStatus="unlisted",selfDeclaredMadeForKids=True,
                                              containsSyntheticMedia=True))
                with factory.begin() as db:
                    plan = db.get(ExportPlan,pid)
                    self.assertTrue(authorize(db,plan))
                    plan.planned_at += timedelta(minutes=3)
                with factory() as db, self.assertRaises(DeliveryBlocked):
                    approved_snapshot(db,workspace,db.get(ExportPlan,pid))
                with factory() as db:
                    record_decision(pid,PlanChange(state="suspended",reason="Stop approved plan",
                        expected_updated_at=calendar(db)["plans"][0]["updated_at"]),db)
                with factory() as db, self.assertRaises(DeliveryBlocked):
                    authorize(db,db.get(ExportPlan,pid))

    def test_owner_pause_blocks_new_submission_before_authorization(self):
        from tempfile import TemporaryDirectory
        from app.services import worker_controls
        from app.services.delivery_journal import claim, DeliveryBlocked, latest
        args = self.due_plan()
        with TemporaryDirectory() as directory, patch.object(worker_controls, "ROOT", Path(directory).resolve() / "controls"):
            for target in ("X", "publishing"):
                worker_controls.set_paused(target, True)
                with self.assertRaisesRegex(DeliveryBlocked, "paused"):
                    claim(*args, lambda db, plan: self.fail("authorization reached"))
                self.assertIsNone(latest(self.db, args[2]))
                worker_controls.set_paused(target, False)
            self.assertEqual(claim(*args, lambda db, plan: True)["state"], "submitting")

    def test_delivery_restart_and_receipt_identity(self):
        from app.services.delivery_journal import claim, record, DeliveryBlocked
        from app.api.distribution import cancel, Cancel
        from fastapi import HTTPException
        args = self.due_plan()
        allow = lambda db, plan: True
        with self.assertRaises(DeliveryBlocked):
            claim(*args, lambda db, plan: False)
        with self.assertRaises(DeliveryBlocked):
            claim(args[0],str(uuid4()),args[2],allow)
        item = claim(*args, allow)
        with self.assertRaises(DeliveryBlocked):
            claim(sessionmaker(self.engine), *args[1:], allow)
        from app.services.delivery_journal import delivery_summary
        pending = record(*args, item["event_id"], "unknown")
        summary = delivery_summary(self.db, args[1])
        self.assertEqual(summary["awaiting_reconciliation"], 1)
        self.assertIsNone(summary["verified_posts"])
        self.db.rollback()
        with self.assertRaises(DeliveryBlocked):
            record(*args, pending["event_id"], "throttled")
        accepted = record(*args, pending["event_id"], "accepted", remote_id="test-id")
        with self.assertRaises(DeliveryBlocked):
            record(*args, accepted["event_id"], "verified", remote_id="other")
        verified = record(*args, accepted["event_id"], "verified", remote_id="test-id")
        self.assertEqual(verified["state"], "verified")
        self.assertEqual(delivery_summary(self.db,args[1])["delivery_states"], {"verified":1})
        self.assertIsNone(delivery_summary(self.db,str(uuid4()))["verified_posts"])
        self.db.rollback()
        with self.assertRaises(DeliveryBlocked):
            claim(*args,allow)
        self.db.rollback()
        with self.assertRaisesRegex(HTTPException,"Reconcile"):
            cancel(args[2],Cancel(expected_updated_at="old"),self.db)

    def test_delivery_throttle_and_expired_grant(self):
        from app.services.delivery_journal import claim, record, DeliveryBlocked
        from app.models import DeliveryEvent
        args = self.due_plan()
        allow = lambda db, plan: True
        start = claim(*args,allow)
        after = datetime.now(timezone.utc) + timedelta(seconds=180)
        waiting = record(*args,start["event_id"],"throttled",wait_seconds=180)
        self.assertGreaterEqual(waiting["retry_after"],after)
        with self.assertRaises(DeliveryBlocked):
            claim(*args,allow)
        self.db.get(DeliveryEvent,waiting["event_id"]).retry_after = datetime.now(timezone.utc)
        self.db.commit()
        second = claim(*args,allow)
        self.assertEqual(second["attempt"],2)
        self.assertEqual(start["request_id"],second["request_id"])
        record(*args,second["event_id"],"expired")
        with self.assertRaises(DeliveryBlocked):
            claim(*args,allow)

    def test_delivery_retry_budget_and_stale_result(self):
        from app.services.delivery_journal import claim, record, DeliveryBlocked, MAX_ATTEMPTS
        from app.models import DeliveryEvent
        args = self.due_plan()
        allow = lambda db, plan: True
        for attempt in range(1, MAX_ATTEMPTS + 1):
            start = claim(*args,allow)
            self.assertEqual(start["attempt"], attempt)
            result = record(*args,start["event_id"],"throttled")
            with self.assertRaises(DeliveryBlocked):
                record(*args,start["event_id"],"accepted",remote_id="late")
            if attempt < MAX_ATTEMPTS:
                self.db.get(DeliveryEvent,result["event_id"]).retry_after = datetime.now(timezone.utc)
                self.db.commit()
        self.assertEqual(result["state"], "exhausted")
        with self.assertRaises(DeliveryBlocked):
            claim(*args,allow)

    def test_timeout_reconciles_without_another_submission(self):
        from unittest.mock import Mock
        from app.services.delivery_adapter import submit, reconcile, Receipt
        from app.services.delivery_journal import DeliveryBlocked
        args = self.due_plan()
        provider = Mock()
        provider.submit.side_effect = TimeoutError("Synthetic ambiguity")
        authorize = lambda db, plan: True
        provider.upload.digest = "0" * 64
        with self.assertRaises(DeliveryBlocked):
            submit(*args,provider,authorize)
        provider.submit.assert_not_called()
        provider.upload = None
        self.assertEqual(submit(*args,provider,authorize)["state"],"unknown")
        from app.models import DeliveryEvent
        with args[0]() as db:
            event = db.scalar(select(DeliveryEvent).where(DeliveryEvent.plan_id==args[2],
                                                        DeliveryEvent.state=="submitting"))
            self.assertEqual(len(event.media_sha256),64)
        with self.assertRaises(DeliveryBlocked):
            submit(*args,provider,authorize)
        plan, destination, _ = provider.submit.call_args.args
        for result in (Receipt(plan,destination,"unknown"),Receipt(plan,"wrong","accepted","x")):
            provider.lookup.return_value = result
            with self.assertRaises(DeliveryBlocked):
                reconcile(*args,provider)
        for state in ("accepted","verified"):
            provider.lookup.return_value = Receipt(plan,destination,state,"post-1")
            self.assertEqual(reconcile(*args,provider)["state"],state)
        provider.submit.assert_called_once()

    def test_youtube_preflight_and_exact_approval(self):
        from dataclasses import replace
        from unittest.mock import Mock
        from app.api.distribution import youtube_preview, YouTubePreview
        from app.models import ExportPlan, DeliveryEvent
        from app.services.youtube_auth import Binding
        from app.services.youtube_delivery import submit_approved, prepare
        from app.services.delivery_journal import DeliveryBlocked
        factory, workspace, pid = self.due_plan("YouTube Shorts")
        options = YouTubePreview(privacy="private", made_for_kids=False, synthetic_media=True)
        preview = youtube_preview(pid, options, self.db)
        self.assertFalse(preview["publishing_authorized"])
        self.assertEqual(preview["metadata"]["status"]["privacyStatus"], "private")
        self.assertNotIn("path", str(preview))
        plan = self.db.get(ExportPlan,pid)
        spec = prepare(self.db,workspace,plan,**options.model_dump())
        account = Mock()
        account.binding = Binding(workspace,plan.destination_id,"UC"+"a"*22,"test")
        self.db.rollback()
        for altered, allow in ((replace(spec,title="Different"),True),(spec,False)):
            with self.assertRaises(DeliveryBlocked):
                submit_approved(factory,account,altered,lambda binding,upload: allow)
        account.access.assert_not_called()
        self.assertEqual(self.count(DeliveryEvent),0)

    def test_youtube_timeout_to_verified_metrics(self):
        import httpx
        import os
        from unittest.mock import patch
        from app.models import ExportPlan
        from app.services.youtube_auth import Binding, Account, TOKEN, API, SCOPES
        from app.services.youtube_delivery import prepare, submit_approved, recovery_adapter, UPLOAD
        from app.services.youtube_metrics import verified_video, counters
        from app.services.delivery_adapter import reconcile
        from test_youtube_delivery import Store, CHANNEL, VIDEO

        factory, workspace, pid = self.due_plan("YouTube Shorts")
        plan = self.db.get(ExportPlan,pid)
        spec = prepare(self.db,workspace,plan,"public",False,False)
        binding = Binding(workspace,plan.destination_id,CHANNEL,"test")
        self.db.rollback()
        writes = []
        def respond(req):
            path = str(req.url).split("?")[0]
            if path == TOKEN:
                return httpx.Response(200,json=dict(access_token="synthetic",token_type="Bearer",
                                                    scope=" ".join(SCOPES)))
            if path == API+"channels":
                return httpx.Response(200,json={"items":[{"id":CHANNEL,"snippet":{"customUrl":"@test"}}]})
            if path == UPLOAD:
                if req.method == "POST":
                    return httpx.Response(200,headers={"Location":UPLOAD+"?upload_id=fixture"})
                if req.content:
                    writes.append(len(req.content))
                    raise httpx.ReadTimeout("Response lost")
                return httpx.Response(201,json={"id":VIDEO})
            self.assertEqual(path,API+"videos")
            return httpx.Response(200,json={"items":[{"id":VIDEO,"snippet":{"channelId":CHANNEL},
                "status":{"uploadStatus":"processed","privacyStatus":"public"},"statistics":{"viewCount":"14"}}]})

        self.enterContext(patch.dict(os.environ,CLIPFLOW_GOOGLE_CLIENT_ID="test",CLIPFLOW_GOOGLE_CLIENT_SECRET="test"))
        http = self.enterContext(httpx.Client(transport=httpx.MockTransport(respond)))
        store = Store()
        account = Account(binding,http,store)
        account.save("synthetic")
        result = submit_approved(factory,account,spec,lambda b,u: b==binding and u==spec)
        self.assertEqual(result["state"],"unknown")
        for expected in ("accepted","verified"):
            with factory() as db:
                adapter = recovery_adapter(Account(binding,http,store),db.get(ExportPlan,pid))
            self.assertEqual(reconcile(factory,workspace,pid,adapter)["state"],expected)
        self.assertEqual(len(writes),1)
        self.assertEqual(counters(account,verified_video(self.db,binding,pid))["views"],14)

    def test_withdrawal_never_discards_delivery_activity(self):
        from app.api.distribution import calendar, Withdrawal, withdraw_handoff
        from app.models import DeliveryEvent, ExportPlan
        from fastapi import HTTPException
        from uuid import UUID
        _, _, pid = self.due_plan()
        plan = self.db.get(ExportPlan, pid)
        identifier = UUID(plan.handoff_id)
        plan.status = "cancelled"
        self.db.add(DeliveryEvent(plan_id=pid, sequence=1, attempt=1, state="unknown",
                                  recorded_at=datetime.now(timezone.utc)))
        self.db.commit()
        self.assertFalse(calendar(self.db)["handoffs"][0]["can_withdraw"])
        self.db.rollback()
        body = Withdrawal(reason="Attempt to withdraw", confirmed_unpublished=True)
        with self.assertRaises(HTTPException) as exc:
            withdraw_handoff(identifier, body, self.db)
        self.assertEqual(exc.exception.status_code, 409)
        self.db.rollback()
        self.assertIsNone(self.db.get(PublishingHandoff, str(identifier)).withdrawn_at)

    def test_withdraw_then_review_and_requeue(self):
        from app.api.distribution import calendar, cancel, Cancel, Withdrawal, withdraw_handoff, validate_handoff
        from app.services import clip_review_service as reviews
        from app.services.replenishment_service import evaluate_refill
        from app.services.owner_handoff_service import create_owner_direct_handoff
        from fastapi import HTTPException
        from uuid import UUID
        factory, ws, _ = self.due_plan()
        plan = calendar(self.db)["plans"][0]
        identifier = UUID(plan["handoff_id"])
        cid = self.clip.id
        body = Withdrawal(reason="Review this cut again", confirmed_unpublished=True)
        self.db.rollback()
        with self.assertRaises(HTTPException):
            withdraw_handoff(identifier, body, self.db)
        self.db.rollback()
        from app.api.distribution import PlanChange, record_decision
        confirmed = record_decision(UUID(plan["id"]), PlanChange(state="confirmed_unpublished",
            reason="Fixture confirmed unused", expected_updated_at=plan["updated_at"]), self.db)
        cancel(UUID(plan["id"]), Cancel(expected_updated_at=confirmed["updated_at"]), self.db)
        self.assertTrue(calendar(self.db)["handoffs"][0]["can_withdraw"])
        self.db.rollback()
        self.assertTrue(withdraw_handoff(identifier, body, self.db)["changed"])
        self.assertFalse(withdraw_handoff(identifier, body, self.db)["changed"])
        self.db.rollback()
        self.assertFalse(calendar(self.db)["handoffs"])
        self.assertNotIn("handoffs_unreconciled", evaluate_refill(self.db, ws)["blockers"])
        self.assertEqual(self.db.get(ClipAsset, cid).review_status, "pending_review")
        self.db.rollback()
        with patch.object(reviews, "SessionLocal", factory):
            reviews.approve_clip(cid, "Verified again")
        with factory.begin() as db:
            fresh = create_owner_direct_handoff(db, ws, cid)
            self.assertNotEqual(fresh["handoff_id"], str(identifier))
        with factory() as db:
            self.assertEqual(len(calendar(db)["handoffs"]), 1)
            with self.assertRaises(HTTPException):
                validate_handoff(db, ws, db.get(PublishingHandoff, str(identifier)), datetime.now(timezone.utc))
            validate_handoff(db, ws, db.get(PublishingHandoff, fresh["handoff_id"]), datetime.now(timezone.utc))

    def test_dismiss_duplicate_preserves_valid_plan(self):
        from app.api.distribution import calendar, validate_handoff
        from app.services import clip_review_service as reviews, autopilot_media_validation as media
        from app.services.clip_identity import duplicate_gate
        from fastapi import HTTPException
        factory, ws, _ = self.due_plan()
        clip = self.clip
        hid = calendar(self.db)["handoffs"][0]["id"]
        original = media.BACKEND_DIR / clip.clip_path
        path = original.with_name("second.mp4")
        path.write_bytes(original.read_bytes())
        peer = ClipAsset(candidate_id=clip.candidate_id, version=74, title="Copy",
            clip_path=str(path.relative_to(media.BACKEND_DIR)), file_size_bytes=clip.file_size_bytes,
            duration_seconds=clip.duration_seconds, quality_status="passed", review_status="pending_review")
        self.db.add(peer)
        self.db.flush()
        cid, other = clip.id, peer.id
        self.db.commit()
        with patch.object(reviews, "SessionLocal", factory):
            with self.assertRaises(HTTPException):
                reviews.reject_clip(other, duplicate_of=other)
            reviews.reject_clip(other, duplicate_of=cid)
        with factory() as db:
            self.assertIsNone(duplicate_gate(db, db.get(ClipAsset, cid), ws))
            validate_handoff(db, ws, db.get(PublishingHandoff, hid), datetime.now(timezone.utc))

    def test_manual_export_schedule(self):
        from app.api.distribution import Profile, Slot, Cancel, add_profile, calendar, plan, cancel, download
        from fastapi import HTTPException
        self.workspace.slug = "default"
        self.db.commit()
        self.prepare_approved()
        self.assertEqual(self.batch()["queued"], 1)
        self.db.commit()
        account = add_profile(Profile(platform="X", handle="@test", timezone_name="America/Detroit",
                                      daily_limit=1, spacing_minutes=60), self.db)
        self.assertFalse(account["connected"])
        handoff = calendar(self.db)["handoffs"][0]
        self.assertTrue(handoff["rights_confirmed"])
        self.assertEqual(handoff["video_id"], self.video_id)
        from app.services.clip_library_service import list_clips
        self.assertEqual(list_clips(db=self.db, view="schedule")["total"], 0)
        self.db.commit()
        slot = Slot(destination_id=account["id"], handoff_id=handoff["id"],
                    planned_at=datetime.now(timezone.utc) + timedelta(days=2))
        from app.api.distribution import preview
        report = preview(slot, self.db)
        self.assertEqual(report["remaining_slots"], 0)
        self.assertFalse(report["publishing_authorized"])
        self.assertFalse(calendar(self.db)["plans"])
        self.db.rollback()
        first = plan(slot, self.db)
        self.assertFalse(first["publishing_authorized"])
        self.assertEqual(download(first["id"], self.db).media_type, "video/mp4")
        self.db.rollback()
        self.assertTrue(preview(slot, self.db)["unchanged"])
        self.db.rollback()
        self.assertFalse(plan(slot, self.db)["changed"])
        self.db.rollback()
        slot.planned_at += timedelta(hours=1)
        with self.assertRaises(HTTPException):
            plan(slot, self.db)
        self.db.rollback()
        slot.expected_updated_at = calendar(self.db)["plans"][0]["updated_at"]
        self.db.commit()
        self.assertEqual(plan(slot, self.db)["id"], first["id"])
        row = calendar(self.db)["plans"][0]
        self.db.commit()
        cancel(row["id"], Cancel(expected_updated_at=row["updated_at"]), self.db)
        self.assertEqual(calendar(self.db)["plans"][0]["status"], "cancelled")
        with self.assertRaises(HTTPException):
            download(first["id"], self.db)
        self.db.commit()
        slot.planned_at += timedelta(days=45)
        with self.assertRaisesRegex(HTTPException, "rights"):
            preview(slot, self.db)
        self.db.rollback()
        with self.assertRaisesRegex(HTTPException, "rights"):
            plan(slot, self.db)

    def test_hold_after_approval_prevents_queue(self):
        self.prepare_approved()
        self.hold_operation()
        self.assertEqual(self.batch()["queued"], 0)
        self.assertEqual(self.count(PublishingHandoff), 0)

    def test_missing_rights_cannot_queue(self):
        self.prepare_approved(rights=False)
        self.assertEqual(self.batch()["blocked"], 1)
        self.assertEqual(self.count(PublishingHandoff), 0)

    def test_score_changed_after_dry_run(self):
        self.prepare_approved()
        self.assertEqual(self.batch(True)["planned"], 1)
        self.score.overall_score = 0
        self.assertEqual(self.batch()["blocked"], 1)
        self.assertEqual(self.count(PublishingHandoff), 0)


if __name__ == "__main__":

    unittest.main()
