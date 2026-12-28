"""Verified post metric snapshots, slot optimization, and scoring feedback.

Never fabricates metrics: missing provider counters stay null, and unverified
plans cannot record snapshots.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models import (
    Candidate,
    ClipAsset,
    Destination,
    ExportPlan,
    MetricSnapshot,
    ProcessingJob,
    PublishingHandoff,
    SourceEntry,
    Video,
)
from app.services.delivery_journal import latest as latest_delivery

HISTORY_MAX_DAYS = 90
MIN_SLOT_SAMPLES = 2


class AnalyticsSnapshotError(ValueError):
    """Snapshot violated verification, identity, or value constraints."""


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _video_niche(db, workspace: str, clip_asset_id: str) -> str | None:
    row = db.execute(
        select(Video.id)
        .select_from(ClipAsset)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(ClipAsset.id == clip_asset_id, Video.workspace_id == workspace)
    ).first()
    if not row:
        return None
    niche = db.scalar(
        select(SourceEntry.niche)
        .where(
            SourceEntry.workspace_id == workspace,
            SourceEntry.video_id == row[0],
            SourceEntry.niche.is_not(None),
        )
        .order_by(SourceEntry.created_at.desc())
        .limit(1)
    )
    return niche.strip() if isinstance(niche, str) and niche.strip() else None


def record_snapshot(
    db,
    workspace: str,
    *,
    plan_id: str,
    observed_at: datetime,
    views: int | None = None,
    likes: int | None = None,
    comments: int | None = None,
    shares: int | None = None,
    watch_time_seconds: float | None = None,
    retention_pct: float | None = None,
    source: str = "provider_api",
) -> MetricSnapshot:
    if source not in {"provider_api", "operator_verified"}:
        raise AnalyticsSnapshotError("Unsupported metric snapshot source.")
    if observed_at.tzinfo is None:
        raise AnalyticsSnapshotError("Observation timestamp must include a time zone.")
    obs_utc = observed_at.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if obs_utc > now + timedelta(minutes=5):
        raise AnalyticsSnapshotError("Observation timestamp cannot be in the future.")

    for name, val in (("views", views), ("likes", likes), ("comments", comments), ("shares", shares)):
        if val is not None and (type(val) is not int or val < 0):
            raise AnalyticsSnapshotError(f"{name} must be a non-negative integer or null.")
    if watch_time_seconds is not None and (
        type(watch_time_seconds) not in (int, float) or watch_time_seconds < 0
    ):
        raise AnalyticsSnapshotError("watch_time_seconds must be non-negative or null.")
    if retention_pct is not None and (
        type(retention_pct) not in (int, float) or not (0.0 <= float(retention_pct) <= 100.0)
    ):
        raise AnalyticsSnapshotError("retention_pct must be between 0 and 100 or null.")

    row = db.execute(
        select(ExportPlan, Destination, PublishingHandoff)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .join(PublishingHandoff, PublishingHandoff.id == ExportPlan.handoff_id)
        .where(
            ExportPlan.id == str(plan_id),
            Destination.workspace_id == workspace,
            PublishingHandoff.workspace_id == workspace,
        )
    ).first()
    if not row:
        raise AnalyticsSnapshotError("Export plan not found in workspace.")
    plan, destination, handoff = row

    event = latest_delivery(db, plan.id)
    if not event or event.state != "verified" or not event.remote_id:
        raise AnalyticsSnapshotError("Metrics require a verified publication receipt.")

    existing = db.scalar(
        select(MetricSnapshot.id).where(
            MetricSnapshot.plan_id == plan.id,
            MetricSnapshot.observed_at == obs_utc,
        )
    )
    if existing:
        raise AnalyticsSnapshotError("A snapshot for this plan and observation time already exists.")

    snapshot = MetricSnapshot(
        workspace_id=workspace,
        plan_id=plan.id,
        destination_id=destination.id,
        clip_asset_id=handoff.clip_asset_id,
        platform=destination.platform,
        remote_id=event.remote_id,
        niche=_video_niche(db, workspace, handoff.clip_asset_id),
        observed_at=obs_utc,
        views=views,
        likes=likes,
        comments=comments,
        shares=shares,
        watch_time_seconds=float(watch_time_seconds) if watch_time_seconds is not None else None,
        retention_pct=float(retention_pct) if retention_pct is not None else None,
        source=source,
        recorded_at=now,
    )
    db.add(snapshot)
    db.flush()
    return snapshot


def serialize_snapshot(row: MetricSnapshot) -> dict:
    return {
        "id": row.id,
        "plan_id": row.plan_id,
        "destination_id": row.destination_id,
        "clip_asset_id": row.clip_asset_id,
        "platform": row.platform,
        "remote_id": row.remote_id,
        "niche": row.niche,
        "observed_at": _utc(row.observed_at),
        "views": row.views,
        "likes": row.likes,
        "comments": row.comments,
        "shares": row.shares,
        "watch_time_seconds": row.watch_time_seconds,
        "retention_pct": row.retention_pct,
        "source": row.source,
        "recorded_at": _utc(row.recorded_at),
    }


def _latest_snapshots_per_plan(db, workspace: str) -> list[MetricSnapshot]:
    latest_time = (
        select(
            MetricSnapshot.plan_id,
            func.max(MetricSnapshot.observed_at).label("max_obs"),
        )
        .where(MetricSnapshot.workspace_id == workspace)
        .group_by(MetricSnapshot.plan_id)
        .subquery()
    )
    rows = db.scalars(
        select(MetricSnapshot)
        .join(
            latest_time,
            (MetricSnapshot.plan_id == latest_time.c.plan_id)
            & (MetricSnapshot.observed_at == latest_time.c.max_obs),
        )
        .where(MetricSnapshot.workspace_id == workspace)
        .order_by(MetricSnapshot.observed_at.desc(), MetricSnapshot.id.desc())
    ).all()
    seen = set()
    unique = []
    for row in rows:
        if row.plan_id not in seen:
            seen.add(row.plan_id)
            unique.append(row)
    return unique


def list_snapshots(db, workspace: str, *, limit: int = 50) -> list[dict]:
    rows = db.scalars(
        select(MetricSnapshot)
        .where(MetricSnapshot.workspace_id == workspace)
        .order_by(MetricSnapshot.observed_at.desc(), MetricSnapshot.recorded_at.desc())
        .limit(limit)
    ).all()
    return [serialize_snapshot(r) for r in rows]


def snapshot_summary(db, workspace: str) -> dict:
    """Aggregate latest verified snapshots per plan. Missing metrics stay null."""
    latest_rows = _latest_snapshots_per_plan(db, workspace)
    total_snapshots = db.scalar(
        select(func.count())
        .select_from(MetricSnapshot)
        .where(MetricSnapshot.workspace_id == workspace)
    ) or 0

    if not latest_rows:
        return {
            "views": None,
            "likes": None,
            "comments": None,
            "shares": None,
            "retention": None,
            "snapshot_count": 0,
            "measured_posts": 0,
            "by_platform": [],
            "by_niche": [],
            "recent_snapshots": [],
        }

    def sum_or_none(attr: str):
        vals = [getattr(r, attr) for r in latest_rows if getattr(r, attr) is not None]
        return sum(vals) if vals else None

    retentions = [r.retention_pct for r in latest_rows if r.retention_pct is not None]
    avg_retention = round(mean(retentions), 2) if retentions else None

    by_platform_map: dict[str, list[MetricSnapshot]] = defaultdict(list)
    by_niche_map: dict[str, list[MetricSnapshot]] = defaultdict(list)
    for r in latest_rows:
        by_platform_map[r.platform].append(r)
        by_niche_map[r.niche or "uncategorized"].append(r)

    def summarize_group(label_key: str, groups: dict[str, list[MetricSnapshot]]):
        out = []
        for name, items in sorted(groups.items()):
            v = [i.views for i in items if i.views is not None]
            l = [i.likes for i in items if i.likes is not None]
            ret = [i.retention_pct for i in items if i.retention_pct is not None]
            out.append({
                label_key: name,
                "posts": len(items),
                "views": sum(v) if v else None,
                "likes": sum(l) if l else None,
                "avg_retention_pct": round(mean(ret), 2) if ret else None,
            })
        return out

    return {
        "views": sum_or_none("views"),
        "likes": sum_or_none("likes"),
        "comments": sum_or_none("comments"),
        "shares": sum_or_none("shares"),
        "retention": avg_retention,
        "snapshot_count": total_snapshots,
        "measured_posts": len(latest_rows),
        "by_platform": summarize_group("platform", by_platform_map),
        "by_niche": summarize_group("niche", by_niche_map),
        "recent_snapshots": list_snapshots(db, workspace, limit=10),
    }


def _engagement_signal(snapshot: MetricSnapshot) -> float | None:
    if snapshot.views is None and snapshot.likes is None and snapshot.comments is None:
        return None
    views = float(snapshot.views or 0)
    likes = float(snapshot.likes or 0)
    comments = float(snapshot.comments or 0)
    shares = float(snapshot.shares or 0)
    ret_bonus = (snapshot.retention_pct / 100.0) if snapshot.retention_pct is not None else 0.0
    return views + 5.0 * likes + 10.0 * comments + 15.0 * shares + (views * ret_bonus)


def recommended_slots(db, workspace: str, destination_id: str) -> dict:
    """Rank posting hours in the destination's timezone from verified post snapshots."""
    destination = db.get(Destination, str(destination_id))
    if not destination or destination.workspace_id != workspace:
        raise AnalyticsSnapshotError("Destination unavailable.")

    zone = ZoneInfo(destination.timezone_name)
    latest_rows = _latest_snapshots_per_plan(db, workspace)
    dest_rows = [r for r in latest_rows if r.destination_id == destination.id]
    basis = "destination_verified_snapshots"
    if len(dest_rows) < MIN_SLOT_SAMPLES:
        platform_rows = [r for r in latest_rows if r.platform == destination.platform]
        if len(platform_rows) >= MIN_SLOT_SAMPLES:
            dest_rows = platform_rows
            basis = "platform_verified_snapshots"

    plan_times = {}
    if dest_rows:
        plans = db.scalars(
            select(ExportPlan).where(ExportPlan.id.in_([r.plan_id for r in dest_rows]))
        ).all()
        plan_times = {p.id: _as_utc(p.planned_at) for p in plans}

    hourly: dict[int, list[tuple[float, int | None, float | None]]] = defaultdict(list)
    used_samples = 0
    for snap in dest_rows:
        planned = plan_times.get(snap.plan_id)
        score = _engagement_signal(snap)
        if planned is None or score is None:
            continue
        local_hour = planned.astimezone(zone).hour
        hourly[local_hour].append((score, snap.views, snap.retention_pct))
        used_samples += 1

    if used_samples < MIN_SLOT_SAMPLES:
        return {
            "destination_id": destination.id,
            "platform": destination.platform,
            "timezone": destination.timezone_name,
            "basis": "insufficient_data",
            "sample_posts": used_samples,
            "recommended_hours": [],
            "note": (
                f"At least {MIN_SLOT_SAMPLES} verified posts with measured performance "
                "are required before recommending posting hours."
            ),
        }

    ranked = []
    for hour, entries in hourly.items():
        scores = [e[0] for e in entries]
        views_list = [e[1] for e in entries if e[1] is not None]
        ret_list = [e[2] for e in entries if e[2] is not None]
        ranked.append({
            "local_hour": hour,
            "window_label": f"{hour:02d}:00–{(hour + 1) % 24:02d}:00",
            "sample_posts": len(entries),
            "avg_views": round(mean(views_list), 1) if views_list else None,
            "avg_retention_pct": round(mean(ret_list), 2) if ret_list else None,
            "performance_index": round(mean(scores), 2),
        })
    ranked.sort(key=lambda item: (-item["performance_index"], -item["sample_posts"], item["local_hour"]))

    return {
        "destination_id": destination.id,
        "platform": destination.platform,
        "timezone": destination.timezone_name,
        "basis": basis,
        "sample_posts": used_samples,
        "recommended_hours": ranked[:5],
        "note": "Derived strictly from verified publication snapshots in destination local time.",
    }


def historical_scoring_evidence(db, workspace: str, video: Video, now: datetime | None = None) -> tuple[dict, ...]:
    """Build dated historical_analytics evidence from verified snapshots within 90 days."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=HISTORY_MAX_DAYS)
    latest_rows = [
        r for r in _latest_snapshots_per_plan(db, workspace)
        if _as_utc(r.observed_at) >= cutoff and (r.views is not None or r.retention_pct is not None)
    ]
    if not latest_rows:
        return ()

    video_niche = db.scalar(
        select(SourceEntry.niche)
        .where(
            SourceEntry.workspace_id == workspace,
            SourceEntry.video_id == video.id,
            SourceEntry.niche.is_not(None),
        )
        .order_by(SourceEntry.created_at.desc())
        .limit(1)
    )
    matching = [r for r in latest_rows if video_niche and r.niche == video_niche]
    selected = (matching or latest_rows)[:3]

    records = []
    for snap in selected:
        parts = [f"Verified {snap.platform} post snapshot dated {_as_utc(snap.observed_at).date()} UTC"]
        if snap.niche:
            parts.append(f"niche={snap.niche}")
        if snap.views is not None:
            parts.append(f"views={snap.views}")
        if snap.likes is not None:
            parts.append(f"likes={snap.likes}")
        if snap.retention_pct is not None:
            parts.append(f"retention={snap.retention_pct:.1f}%")
        records.append({
            "source": "historical_analytics",
            "reference": f"metric-snapshot:{snap.id}",
            "description": ". ".join(parts) + ".",
        })
    return tuple(records)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mx, my = mean(xs), mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs) ** 0.5
    dy = sum((y - my) ** 2 for y in ys) ** 0.5
    if dx == 0 or dy == 0:
        return None
    return round(num / (dx * dy), 3)


def _submission_panel(db, workspace, snapshot):
    """Use the frozen handoff score and the media actually claimed on the verified attempt."""
    from app.models import DeliveryEvent, ClipScore
    receipt = latest_delivery(db, snapshot.plan_id)
    if (not receipt or receipt.state != "verified" or receipt.remote_id != snapshot.remote_id
            or _as_utc(receipt.recorded_at) > _as_utc(snapshot.observed_at)):
        return None, None
    attempts = db.scalars(select(DeliveryEvent).where(
        DeliveryEvent.plan_id == snapshot.plan_id, DeliveryEvent.state == "submitting",
        DeliveryEvent.sequence < receipt.sequence).order_by(DeliveryEvent.sequence)).all()
    if not attempts or attempts[-1].attempt != receipt.attempt:
        return None, None
    cutoff = attempts[0].recorded_at
    score = db.scalar(select(ClipScore.overall_score).join(
        PublishingHandoff, PublishingHandoff.score_id == ClipScore.id).join(
        ExportPlan, ExportPlan.handoff_id == PublishingHandoff.id).where(
            ExportPlan.id == snapshot.plan_id, ExportPlan.destination_id == snapshot.destination_id,
            PublishingHandoff.workspace_id == workspace, PublishingHandoff.clip_asset_id == snapshot.clip_asset_id,
            ClipScore.clip_asset_id == snapshot.clip_asset_id, ClipScore.scoring_stage == "final",
            ClipScore.created_at < cutoff))
    fingerprint = attempts[-1].media_sha256
    if not fingerprint or len(fingerprint) != 64:
        return score, None
    from app.models import PanelSession
    panel = db.scalar(select(PanelSession).where(
        PanelSession.workspace_id == workspace, PanelSession.clip_asset_id == snapshot.clip_asset_id,
        PanelSession.platform == snapshot.platform, PanelSession.media_sha256 == fingerprint,
        PanelSession.created_at < cutoff).order_by(PanelSession.created_at.desc(), PanelSession.id.desc()).limit(1))
    return score, panel


def submission_evidence(db, workspace, snapshot):
    score, panel = _submission_panel(db, workspace, snapshot)
    return score, panel.average_score if panel else None


def _comparison(samples):
    # Repeated deliveries of a single render must not inflate the sample size.
    pairs = [(mean(x for x,_ in values), mean(y for _,y in values)) for values in samples.values()]
    return dict(samples=len(pairs), correlation=_pearson(
        [x for x,_ in pairs], [y for _,y in pairs]) if len(pairs)>=5 else None)


def _judge_comparisons(db, matched):
    from app.models import PanelVote
    if not matched:
        return []
    votes = defaultdict(list)
    for vote in db.scalars(select(PanelVote).where(PanelVote.session_id.in_(list(matched)))):
        votes[vote.session_id].append(vote)
    cohorts = defaultdict(lambda: defaultdict(list))
    for sid, rows in votes.items():
        panel, observations, cutoff = matched[sid]
        if (not panel.vision_model or len(rows) != panel.panel_size or
                len({v.persona_id for v in rows}) != len(rows) or
                any(v.judge_type != "ai_persona" or _as_utc(v.created_at) >= cutoff for v in rows)):
            continue
        for v in rows:
            key = (panel.platform, panel.vision_model, v.persona_id, v.persona_name)
            cohorts[key][panel.media_sha256].extend((v.score,y) for y in observations)
    return [dict(platform=platform, model=model, persona_id=persona, name=name, **_comparison(samples))
            for (platform,model,persona,name), samples in sorted(cohorts.items())]


def score_calibration(db, workspace: str) -> dict:
    """Compare predicted final ClipScore overall_score vs verified post views & retention."""
    latest_rows = _latest_snapshots_per_plan(db, workspace)
    pairs = []
    for snap in latest_rows:
        if snap.views is None and snap.retention_pct is None:
            continue
        score, _ = submission_evidence(db, workspace, snap)
        if score is None:
            continue
        pairs.append({
            "clip_asset_id": snap.clip_asset_id,
            "platform": snap.platform,
            "predicted_score": float(score),
            "views": snap.views,
            "retention_pct": snap.retention_pct,
        })

    if len(pairs) < 3:
        return {
            "status": "insufficient_data",
            "sample_posts": len(pairs),
            "minimum_required": 3,
            "views_correlation": None,
            "retention_correlation": None,
            "tiers": [],
            "note": "At least 3 verified posts with final scores and measured views/retention are needed to calibrate scoring weights.",
        }

    view_pairs = [(p["predicted_score"], float(p["views"])) for p in pairs if p["views"] is not None]
    ret_pairs = [(p["predicted_score"], float(p["retention_pct"])) for p in pairs if p["retention_pct"] is not None]

    tiers = []
    for label, lo, hi in (("High (80–100)", 80.0, 101.0), ("Medium (60–79)", 60.0, 80.0), ("Low (<60)", 0.0, 60.0)):
        bucket = [p for p in pairs if lo <= p["predicted_score"] < hi]
        if not bucket:
            continue
        v_vals = [p["views"] for p in bucket if p["views"] is not None]
        r_vals = [p["retention_pct"] for p in bucket if p["retention_pct"] is not None]
        tiers.append({
            "tier": label,
            "posts": len(bucket),
            "avg_predicted_score": round(mean(p["predicted_score"] for p in bucket), 1),
            "avg_views": round(mean(v_vals), 1) if v_vals else None,
            "avg_retention_pct": round(mean(r_vals), 2) if r_vals else None,
        })

    return {
        "status": "calibrated",
        "sample_posts": len(pairs),
        "minimum_required": 3,
        "views_correlation": _pearson([a for a, _ in view_pairs], [b for _, b in view_pairs]),
        "retention_correlation": _pearson([a for a, _ in ret_pairs], [b for _, b in ret_pairs]),
        "tiers": tiers,
        "note": "Correlation between final predicted score and observed verified post performance.",
    }


def editorial_feedback(db, workspace):
    """Per-platform comparisons from the latest available observation of each verified post."""
    from app.services.clip_library_service import clip_query

    from app.services.editorial_learning import review_patterns, retention_outlook, duration_band
    patterns = review_patterns(db, workspace)
    latest = _latest_snapshots_per_plan(db, workspace)
    if not latest:
        return {"cuts": [], "duration_groups": [], "advice": [], "panels": [], "patterns":patterns, "outlook":[], "judges":[]}
    clips = {row[0].id: row for row in db.execute(clip_query().where(
        Video.workspace_id == workspace, ClipAsset.id.in_([row.clip_asset_id for row in latest])))}
    groups = defaultdict(list)
    cuts = []
    panel_pairs = defaultdict(lambda: defaultdict(list))
    matched = {}
    for row in latest:
        if row.clip_asset_id not in clips:
            continue
        clip, moment, _, _ = clips[row.clip_asset_id]
        duration = clip.duration_seconds
        score, panel = _submission_panel(db, workspace, row)
        if panel is not None and row.retention_pct is not None:
            panel_pairs[row.platform][panel.media_sha256].append((panel.average_score, row.retention_pct))
            from app.models import DeliveryEvent
            cutoff = _as_utc(db.scalar(select(func.min(DeliveryEvent.recorded_at)).where(
                DeliveryEvent.plan_id==row.plan_id, DeliveryEvent.state=="submitting")))
            _, values, previous = matched.get(panel.id, (panel, [], cutoff))
            values.append(row.retention_pct)
            matched[panel.id] = panel, values, min(previous,cutoff)
        item = dict(clip_id=clip.id, title=clip.title, hook=moment.hook, platform=row.platform,
                    duration=duration, score=score, retention=row.retention_pct, views=row.views,
                    shares=row.shares, watch_seconds=row.watch_time_seconds, source=row.source)
        cuts.append(item)
        band = duration_band(duration)
        groups[(row.platform, band)].append(item)

    results, eligible = [], defaultdict(list)
    for (platform, band), items in sorted(groups.items()):
        retention = [item["retention"] for item in items if item["retention"] is not None]
        group = dict(platform=platform, band=band, posts=len(items), measured=len(retention),
                     retention=round(mean(retention), 1) if retention else None)
        results.append(group)
        if len(retention) >= 3:
            eligible[platform].append(group)
    advice = []
    for platform, bands in eligible.items():
        if len(bands) > 1:
            top, runner = sorted(bands, key=lambda g: g["retention"], reverse=True)[:2]
            gap = round(top["retention"] - runner["retention"], 1)
            if gap > 0:
                advice.append(f"{platform} · Test another {top['band']} cut. Average retention was "
                              f"{gap} percentage points higher than {runner['band']} in this sample.")
    panels = [dict(platform=platform, **_comparison(pairs))
              for platform, pairs in sorted(panel_pairs.items())]
    return {"cuts": cuts[:12], "duration_groups": results, "advice": advice, "panels": panels,
            "judges":_judge_comparisons(db,matched), "patterns":patterns, "outlook":retention_outlook(db, latest, clips)}
