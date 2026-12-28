from datetime import datetime, timedelta, timezone
import unittest
from uuid import uuid4

import test_operator
from app.models import (
    AutopilotEvent,
    AutopilotPolicy,
    ClipAsset,
    ClipAutopilot,
    ClipScore,
    DeliveryEvent,
    Destination,
    ExportPlan,
    PublishingHandoff,
    ReviewDecision,
    SourceEntry,
    Video,
)
from app.services.analytics_feedback import historical_scoring_evidence, recommended_slots
from app.services.autopilot_config import get_default_autopilot_configuration
from sqlalchemy import select

OPS_BASE = "http://testserver/api/v1/operations/"
DIST_BASE = "http://testserver/api/v1/distribution/"


def seed_verified_plan(db, workspace_id, clip_id, *, platform="YouTube Shorts", handle="demo",
                       tz="America/New_York", planned_at=None, verified=True, remote_id="vid12345678"):
    now = datetime.now(timezone.utc)
    planned_at = planned_at or (now - timedelta(hours=3))
    policy = db.scalar(select(AutopilotPolicy).where(AutopilotPolicy.workspace_id == workspace_id))
    if not policy:
        policy = AutopilotPolicy(
            workspace_id=workspace_id,
            version=1,
            configuration=get_default_autopilot_configuration().to_dict(),
        )
        db.add(policy)
        db.flush()
    score = db.scalar(
        select(ClipScore).where(ClipScore.clip_asset_id == clip_id, ClipScore.scoring_stage == "final")
    )
    if not score:
        score = db.scalar(select(ClipScore))
    review = ReviewDecision(
        clip_asset_id=clip_id,
        decision="approved",
        previous_status="pending_review",
        reviewer_type="human",
        reviewer_identifier="owner",
        reason="Test approval",
        created_at=now - timedelta(hours=5),
    )
    db.add(review)
    db.flush()
    lifecycle = db.scalar(select(ClipAutopilot).where(ClipAutopilot.clip_asset_id == clip_id))
    if not lifecycle:
        lifecycle = ClipAutopilot(
            clip_asset_id=clip_id,
            policy_id=policy.id,
            score_id=score.id,
            state="queued",
            approval_origin="human",
            approved_at=now - timedelta(hours=5),
            handoff_at=now - timedelta(hours=5),
            state_version=2,
            created_at=now - timedelta(hours=6),
            updated_at=now - timedelta(hours=5),
        )
        db.add(lifecycle)
        db.flush()
    event = AutopilotEvent(
        clip_autopilot_id=lifecycle.id,
        previous_state="pending_review",
        new_state="approved",
        event="human_approve",
        actor="human",
        state_version=2,
        created_at=now - timedelta(hours=5),
    )
    db.add(event)
    db.flush()
    handoff = db.scalar(select(PublishingHandoff).where(PublishingHandoff.clip_asset_id == clip_id))
    if not handoff:
        handoff = PublishingHandoff(
            workspace_id=workspace_id,
            clip_asset_id=clip_id,
            clip_autopilot_id=lifecycle.id,
            policy_id=policy.id,
            score_id=score.id,
            review_decision_id=review.id,
            approval_event_id=event.id,
            approval_origin="human",
            approved_at=now - timedelta(hours=5),
            lifecycle_version=2,
            policy_snapshot={"configuration": policy.configuration},
            readiness_snapshot={"ready": True},
            created_at=now - timedelta(hours=5),
        )
        db.add(handoff)
        db.flush()
    destination = db.scalar(
        select(Destination).where(
            Destination.workspace_id == workspace_id,
            Destination.platform == platform,
            Destination.handle == handle,
        )
    )
    if not destination:
        destination = Destination(
            workspace_id=workspace_id,
            platform=platform,
            handle=handle,
            timezone_name=tz,
            daily_limit=10,
            spacing_minutes=30,
        )
        db.add(destination)
        db.flush()
    plan = ExportPlan(
        destination_id=destination.id,
        handoff_id=handoff.id,
        planned_at=planned_at,
        status="planned",
        updated_at=now - timedelta(hours=4),
    )
    db.add(plan)
    db.flush()
    if verified:
        db.add(
            DeliveryEvent(
                plan_id=plan.id,
                sequence=1,
                attempt=1,
                state="submitting",
                recorded_at=planned_at,
            )
        )
        db.add(
            DeliveryEvent(
                plan_id=plan.id,
                sequence=2,
                attempt=1,
                state="verified",
                recorded_at=planned_at + timedelta(minutes=2),
                remote_id=remote_id,
            )
        )
    db.commit()
    return destination, handoff, plan


class AnalyticsFeedbackTests(unittest.TestCase):
    def setUp(self):
        test_operator.OperatorTests.setUp(self)
        self.clips = self.db.scalars(select(ClipAsset).order_by(ClipAsset.id)).all()
        self.video = self.db.get(Video, self.video_id)
        self.workspace_id = self.video.workspace_id
        self.db.add(
            SourceEntry(
                workspace_id=self.workspace_id,
                video_id=self.video.id,
                batch_id=str(uuid4()),
                row_number=1,
                method="upload",
                platform="local",
                identity="sha256:" + "a" * 64,
                niche="tech-podcasts",
                status="registered",
                detail="Test upload",
            )
        )
        self.db.commit()

    def test_unverified_plan_cannot_record_snapshot(self):
        _, _, plan = seed_verified_plan(
            self.db, self.workspace_id, self.clips[0].id, verified=False
        )
        now = datetime.now(timezone.utc)
        res = self.api.post(
            OPS_BASE + "metrics/snapshots",
            json=dict(plan_id=plan.id, observed_at=now.isoformat(), views=100),
        )
        self.assertEqual(res.status_code, 409)
        analytics = self.api.get(OPS_BASE + "analytics").json()
        self.assertIsNone(analytics["views"])
        self.assertIsNone(analytics["retention"])
        self.assertEqual(analytics["snapshot_count"], 0)
        self.assertEqual(self.api.get(OPS_BASE + "health").json()["overdue_exports"], 1)
        plan.planned_at = now + timedelta(days=1)
        self.db.commit()
        stats = self.api.get("http://testserver/api/v1/profiles").json()["profiles"][0]["stats"]
        self.assertEqual(stats["overdue_exports"], 0)
        self.assertIsNotNone(stats["next_export_at"])
        self.assertIsNone(stats["last_verified_at"])

    def test_verified_snapshots_aggregate_slot_optimize_and_feed_scoring(self):
        now = datetime.now(timezone.utc)
        # 14:00 America/New_York (19:00 UTC in Dec) vs 09:00 America/New_York (14:00 UTC in Dec)
        t1 = datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
        dest, _, plan1 = seed_verified_plan(
            self.db,
            self.workspace_id,
            self.clips[0].id,
            planned_at=t1,
            remote_id="yt_post_001",
        )
        _, _, plan2 = seed_verified_plan(
            self.db,
            self.workspace_id,
            self.clips[1].id,
            planned_at=t2,
            remote_id="yt_post_002",
        )

        # Before snapshots: insufficient slot data
        slots_before = self.api.get(DIST_BASE + f"destinations/{dest.id}/recommended-slots").json()
        self.assertEqual(slots_before["basis"], "insufficient_data")
        self.assertEqual(slots_before["recommended_hours"], [])

        # Earlier snapshot + newer snapshot on plan1 (only latest counts in totals)
        r1 = self.api.post(
            OPS_BASE + "metrics/snapshots",
            json=dict(
                plan_id=plan1.id,
                observed_at=(now - timedelta(hours=2)).isoformat(),
                views=500,
                likes=20,
                retention_pct=65.0,
            ),
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        r1_dup = self.api.post(
            OPS_BASE + "metrics/snapshots",
            json=dict(
                plan_id=plan1.id,
                observed_at=(now - timedelta(hours=2)).isoformat(),
                views=500,
            ),
        )
        self.assertEqual(r1_dup.status_code, 409)

        r1_latest = self.api.post(
            OPS_BASE + "metrics/snapshots",
            json=dict(
                plan_id=plan1.id,
                observed_at=(now - timedelta(hours=1)).isoformat(),
                views=2500,
                likes=180,
                comments=25,
                retention_pct=78.5,
            ),
        )
        self.assertEqual(r1_latest.status_code, 200, r1_latest.text)

        # Snapshot on plan2 with missing retention (must stay null, never 0)
        r2 = self.api.post(
            OPS_BASE + "metrics/snapshots",
            json=dict(
                plan_id=plan2.id,
                observed_at=(now - timedelta(minutes=30)).isoformat(),
                views=400,
                likes=10,
                retention_pct=None,
            ),
        )
        self.assertEqual(r2.status_code, 200, r2.text)

        analytics = self.api.get(OPS_BASE + "analytics").json()
        self.assertEqual(analytics["views"], 2900)
        self.assertEqual(len(analytics["editorial"]["cuts"]), 2)
        self.assertEqual(sum(group["measured"] for group in analytics["editorial"]["duration_groups"]), 1)
        self.assertEqual(analytics["editorial"]["advice"], [])
        stats = self.api.get("http://testserver/api/v1/profiles").json()["profiles"][0]["stats"]
        self.assertEqual(stats["verified_views"], 2900)
        self.assertIsNotNone(stats["last_verified_at"])
        self.assertEqual(stats["overdue_exports"], 0)
        self.assertEqual(analytics["likes"], 190)
        self.assertEqual(analytics["comments"], 25)
        self.assertIsNone(analytics["shares"])
        self.assertEqual(analytics["retention"], 78.5)
        self.assertEqual(analytics["snapshot_count"], 3)
        self.assertEqual(analytics["measured_posts"], 2)
        self.assertEqual(analytics["by_niche"][0]["niche"], "tech-podcasts")
        self.assertEqual(analytics["by_platform"][0]["platform"], "YouTube Shorts")

        # Recommended slots should rank 14:00 (plan1) ahead of 09:00 (plan2)
        slots = self.api.get(DIST_BASE + f"destinations/{dest.id}/recommended-slots").json()
        self.assertEqual(slots["basis"], "destination_verified_snapshots")
        self.assertEqual(slots["sample_posts"], 2)
        self.assertEqual(slots["recommended_hours"][0]["local_hour"], 14)
        self.assertEqual(slots["recommended_hours"][1]["local_hour"], 9)

        # Scoring feedback evidence uses real metric-snapshot references
        ev = historical_scoring_evidence(self.db, self.workspace_id, self.video, now)
        self.assertEqual(len(ev), 2)
        self.assertTrue(all(item["source"] == "historical_analytics" for item in ev))
        self.assertTrue(all(item["reference"].startswith("metric-snapshot:") for item in ev))
        self.assertIn("tech-podcasts", ev[0]["description"])

        # Unknown destination -> 404
        self.assertEqual(
            self.api.get(DIST_BASE + f"destinations/{uuid4()}/recommended-slots").status_code,
            404,
        )
