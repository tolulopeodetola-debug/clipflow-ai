"""Inactivity-triggered YouTube auto-sourcing from previously registered creators/channels.

When no manual source links or uploads arrive within the configured inactivity window
(default: 3 days / 72 hours), discovers related/recent YouTube videos from registered
creators or channels, deduplicates against prior registrations and cleanup tombstones,
and optionally retrieves, attaches rights, and queues them for clipping.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable
from uuid import uuid4
from xml.etree import ElementTree as ET

import httpx
from sqlalchemy import func, select

from app.models import (
    AutoSourcingConfig,
    AutoSourcingRun,
    ProcessingJob,
    SourceEntry,
    Video,
)
from app.services import link_import, youtube_discovery, youtube_import

CHANNEL_RE = re.compile(r"UC[A-Za-z0-9_-]{22}")
VIDEO_RE = re.compile(r"[A-Za-z0-9_-]{11}")
MANUAL_METHODS = ("paste", "excel", "upload")
RSS_URL = "https://www.youtube.com/feeds/videos.xml"


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    dt = _as_utc(value)
    return dt.isoformat() if dt else None


def get_config(db, workspace: str) -> AutoSourcingConfig:
    record = db.get(AutoSourcingConfig, workspace) if workspace else None
    if record is not None:
        return record
    return AutoSourcingConfig(
        workspace_id=workspace,
        enabled=False,
        inactivity_days=3,
        max_videos_per_run=2,
        auto_approve_youtube_download=False,
        auto_queue_clipping=True,
        auto_record_rights=False,
        target_platforms_json=["YouTube Shorts"],
        updated_at=datetime.now(timezone.utc),
    )


def serialize_config(record: AutoSourcingConfig) -> dict:
    return {
        "enabled": bool(record.enabled),
        "inactivity_days": int(record.inactivity_days),
        "max_videos_per_run": int(record.max_videos_per_run),
        "auto_approve_youtube_download": bool(record.auto_approve_youtube_download),
        "auto_queue_clipping": bool(record.auto_queue_clipping),
        "auto_record_rights": bool(record.auto_record_rights),
        "target_platforms": list(record.target_platforms_json or ["YouTube Shorts"]),
        "updated_at": _iso(record.updated_at),
    }


def serialize_run(row: AutoSourcingRun) -> dict:
    return {
        "id": row.id,
        "triggered_at": _iso(row.triggered_at),
        "dry_run": bool(row.dry_run),
        "forced": bool(row.forced),
        "status": row.status,
        "inactivity_days": int(row.inactivity_days),
        "last_manual_source_at": _iso(row.last_manual_source_at),
        "elapsed_hours": round(row.elapsed_hours, 2) if row.elapsed_hours is not None else None,
        "seed_creators": list(row.seed_creators_json or []),
        "discovered_videos": list(row.discovered_videos_json or []),
        "acquired_video_ids": list(row.acquired_video_ids_json or []),
        "queued_job_ids": list(row.queued_job_ids_json or []),
        "rationale": row.rationale,
    }


def update_config(db, workspace: str, **updates) -> AutoSourcingConfig:
    record = db.get(AutoSourcingConfig, workspace)
    if record is None:
        record = AutoSourcingConfig(workspace_id=workspace, updated_at=datetime.now(timezone.utc))
    for key, value in updates.items():
        if value is None:
            continue
        if key == "target_platforms":
            record.target_platforms_json = list(value)
        elif hasattr(record, key):
            setattr(record, key, value)
    record.updated_at = datetime.now(timezone.utc)
    db.add(record)
    db.flush()
    return record


def recent_runs(db, workspace: str, *, limit: int = 15) -> list[dict]:
    rows = db.scalars(
        select(AutoSourcingRun)
        .where(AutoSourcingRun.workspace_id == workspace)
        .order_by(AutoSourcingRun.triggered_at.desc(), AutoSourcingRun.id.desc())
        .limit(limit)
    ).all()
    return [serialize_run(r) for r in rows]


def inactivity_status(db, workspace: str, config: AutoSourcingConfig, now: datetime | None = None) -> dict:
    """Measure inactivity strictly since the last manual paste, Excel import, or file upload."""
    now = _as_utc(now) or datetime.now(timezone.utc)
    last_manual = db.scalar(
        select(func.max(SourceEntry.created_at)).where(
            SourceEntry.workspace_id == workspace,
            SourceEntry.method.in_(MANUAL_METHODS),
            SourceEntry.status != "invalid",
        )
    )
    last_dt = _as_utc(last_manual)
    required_hours = int(config.inactivity_days) * 24
    if last_dt is None:
        return {
            "last_manual_source_at": None,
            "inactivity_days": int(config.inactivity_days),
            "required_hours": required_hours,
            "elapsed_hours": None,
            "eligible_after": None,
            "elapsed": False,
        }
    elapsed_hours = max(0.0, (now - last_dt).total_seconds() / 3600.0)
    eligible_after = last_dt + timedelta(hours=required_hours)
    return {
        "last_manual_source_at": last_dt.isoformat(),
        "inactivity_days": int(config.inactivity_days),
        "required_hours": required_hours,
        "elapsed_hours": round(elapsed_hours, 2),
        "eligible_after": eligible_after.isoformat(),
        "elapsed": now >= eligible_after,
    }


def extract_registered_seeds(db, workspace: str) -> list[dict]:
    """Gather unique creators, niches, and sample YouTube video IDs from registered sources."""
    entries = db.scalars(
        select(SourceEntry)
        .where(
            SourceEntry.workspace_id == workspace,
            SourceEntry.status != "invalid",
            SourceEntry.duplicate_of.is_(None),
        )
        .order_by(SourceEntry.created_at.desc())
        .limit(200)
    ).all()

    by_key: dict[str, dict] = {}
    for entry in entries:
        creator = (entry.creator or "").strip()
        niche = (entry.niche or "").strip()
        yt_id = (
            entry.identity.removeprefix("youtube:")
            if entry.platform == "youtube" and isinstance(entry.identity, str) and entry.identity.startswith("youtube:")
            else None
        )
        if not creator and not yt_id:
            continue
        seed_key = creator.lower() if creator else f"video:{yt_id}"
        if seed_key not in by_key:
            by_key[seed_key] = {
                "creator": creator or None,
                "channel_id": creator if CHANNEL_RE.fullmatch(creator) else None,
                "niche": niche or None,
                "sample_youtube_ids": [],
                "source_count": 0,
            }
        bucket = by_key[seed_key]
        bucket["source_count"] += 1
        if niche and not bucket["niche"]:
            bucket["niche"] = niche
        if yt_id and yt_id not in bucket["sample_youtube_ids"] and len(bucket["sample_youtube_ids"]) < 3:
            bucket["sample_youtube_ids"].append(yt_id)

    # Also merge profile-configured seed channels, creators, and keywords so brand profiles
    # can auto-source even before manual links are pasted.
    from app.models import ContentProfile

    profile = db.get(ContentProfile, workspace)
    if profile is not None:
        profile_niche = (profile.niche or "").strip() or None
        for ch in list(profile.seed_channels_json or []):
            clean = str(ch or "").strip()
            if not clean:
                continue
            key = clean.lower()
            if key not in by_key:
                by_key[key] = {
                    "creator": clean,
                    "channel_id": clean if CHANNEL_RE.fullmatch(clean) else None,
                    "niche": profile_niche,
                    "sample_youtube_ids": [],
                    "source_count": 0,
                }
        for cr in list(profile.seed_creators_json or []):
            clean = str(cr or "").strip()
            if not clean:
                continue
            key = clean.lower()
            if key not in by_key:
                by_key[key] = {
                    "creator": clean,
                    "channel_id": clean if CHANNEL_RE.fullmatch(clean) else None,
                    "niche": profile_niche,
                    "sample_youtube_ids": [],
                    "source_count": 0,
                }
        if not by_key and profile.keywords_json:
            kw_query = " ".join(str(k).strip() for k in profile.keywords_json[:3] if str(k).strip())
            if kw_query:
                by_key[f"kw:{kw_query.lower()}"] = {
                    "creator": kw_query,
                    "channel_id": None,
                    "niche": profile_niche,
                    "sample_youtube_ids": [],
                    "source_count": 0,
                }

    return list(by_key.values())


def known_youtube_identities(db, workspace: str) -> set[str]:
    return set(
        db.scalars(
            select(SourceEntry.identity).where(
                SourceEntry.workspace_id == workspace,
                SourceEntry.platform == "youtube",
                SourceEntry.identity.is_not(None),
            )
        ).all()
    )


def fetch_channel_rss(channel_id: str, *, limit: int = 10, http_get: Callable | None = None) -> list[dict]:
    """Zero-API-key YouTube channel discovery via YouTube's official Atom RSS feed."""
    if not CHANNEL_RE.fullmatch(channel_id):
        return []
    getter = http_get or httpx.get
    try:
        resp = getter(
            RSS_URL,
            params={"channel_id": channel_id},
            timeout=10,
            follow_redirects=False,
        )
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.text)
    except (httpx.HTTPError, ET.ParseError, ValueError):
        return []

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
    }
    results: list[dict] = []
    for entry in root.findall("atom:entry", ns):
        vid = (entry.findtext("yt:videoId", "", ns) or "").strip()
        if not VIDEO_RE.fullmatch(vid):
            continue
        title = (entry.findtext("atom:title", "", ns) or "").strip()[:200]
        author = (entry.findtext("atom:author/atom:name", "", ns) or "").strip()[:200]
        published = (entry.findtext("atom:published", "", ns) or "").strip()
        results.append({
            "video_id": vid,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": title or vid,
            "creator": author or channel_id,
            "channel_id": channel_id,
            "published_at": published or None,
            "discovery_source": "youtube_rss",
        })
        if len(results) >= limit:
            break
    return results


def search_yt_dlp_flat(query: str, *, limit: int = 6) -> list[dict]:
    """Zero-API-key fallback search via yt-dlp flat-playlist metadata."""
    clean = re.sub(r"[\r\n\t]+", " ", query).strip()[:120]
    if not clean:
        return []
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        args = [
            sys.executable, "-I", "-m", "yt_dlp",
            "--ignore-config", "--no-plugin-dirs", "--no-remote-components",
            "--no-cache-dir", "--no-warnings", "--flat-playlist",
            "--skip-download", "--dump-single-json", "--socket-timeout", "15",
            "--", f"ytsearch{max(1, min(limit, 10))}:{clean}",
        ]
        try:
            proc = subprocess.run(
                args,
                cwd=directory,
                env=youtube_import._safe_subprocess_env(directory),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=30,
            )
            payload = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        except (OSError, subprocess.SubprocessError, ValueError):
            return []
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return []
    results: list[dict] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        vid = str(item.get("id") or "").strip()
        if not VIDEO_RE.fullmatch(vid):
            continue
        results.append({
            "video_id": vid,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": str(item.get("title") or vid).strip()[:200],
            "creator": str(item.get("uploader") or item.get("channel") or clean).strip()[:200],
            "channel_id": str(item.get("channel_id") or "").strip() or None,
            "published_at": None,
            "discovery_source": "yt_dlp_search",
        })
    return results


def discover_related_youtube_videos(
    seeds: list[dict],
    *,
    known_identities: set[str],
    limit: int = 10,
    metadata_fetcher: Callable[[str], dict] | None = None,
    rss_fetcher: Callable[[str], list[dict]] | None = None,
    search_fetcher: Callable[[str], list[dict]] | None = None,
) -> list[dict]:
    """Find fresh YouTube videos from registered creators/channels, excluding known IDs."""
    meta_fn = metadata_fetcher or youtube_import.fetch_video_metadata
    rss_fn = rss_fetcher or fetch_channel_rss
    search_fn = search_fetcher or search_yt_dlp_flat

    seen_ids = {ident.removeprefix("youtube:") for ident in known_identities if ident.startswith("youtube:")}
    discovered: list[dict] = []

    for seed in seeds[:5]:
        channel_id = seed.get("channel_id")
        creator = seed.get("creator")
        niche = seed.get("niche")

        # Resolve channel_id from a registered sample video ID if missing.
        if not channel_id and seed.get("sample_youtube_ids"):
            meta = meta_fn(seed["sample_youtube_ids"][0])
            if isinstance(meta, dict):
                cid = str(meta.get("channel_id") or "").strip()
                if CHANNEL_RE.fullmatch(cid):
                    channel_id = cid
                if not creator and meta.get("uploader"):
                    creator = str(meta["uploader"]).strip()

        candidates: list[dict] = []
        # 1. Official YouTube Data API if configured
        if youtube_discovery.configured() and (channel_id or creator):
            try:
                api_res = youtube_discovery.search(channel_id or creator, None, None, "date")
                for v in api_res.get("videos", []):
                    candidates.append({
                        "video_id": v["id"],
                        "url": f"https://www.youtube.com/watch?v={v['id']}",
                        "title": v["title"],
                        "creator": v["creator"],
                        "channel_id": v.get("channel_id"),
                        "published_at": _iso(v.get("published_at")),
                        "discovery_source": "youtube_api",
                    })
            except Exception:
                pass

        # 2. Zero-API-key YouTube channel Atom RSS feed
        if not candidates and channel_id:
            candidates.extend(rss_fn(channel_id))

        # 3. Zero-API-key yt-dlp creator + niche related search fallback
        if len(candidates) < 2 and creator:
            query = f"{creator} {niche}".strip() if niche else creator
            candidates.extend(search_fn(query))

        for item in candidates:
            vid = item.get("video_id")
            if not vid or not VIDEO_RE.fullmatch(vid) or vid in seen_ids:
                continue
            seen_ids.add(vid)
            discovered.append({
                "video_id": vid,
                "url": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
                "title": item.get("title") or vid,
                "creator": item.get("creator") or creator or "YouTube Creator",
                "channel_id": item.get("channel_id") or channel_id,
                "niche": niche,
                "published_at": item.get("published_at"),
                "discovery_source": item.get("discovery_source") or "youtube_rss",
            })
            if len(discovered) >= limit * 2:
                break

    # Prefer direct channel uploads (youtube_api / youtube_rss) and normal videos ahead of livestreams/search.
    discovered.sort(
        key=lambda item: (
            "🔴" in (item.get("title") or "")
            or "[live]" in (item.get("title") or "").lower(),
            0 if item.get("discovery_source") in ("youtube_api", "youtube_rss") else 1,
        )
    )
    return discovered[:limit]


def evaluate_auto_sourcing(
    db,
    workspace: str,
    *,
    now: datetime | None = None,
    discover: bool = False,
    metadata_fetcher: Callable[[str], dict] | None = None,
    rss_fetcher: Callable[[str], list[dict]] | None = None,
    search_fetcher: Callable[[str], list[dict]] | None = None,
) -> dict:
    """Inspect inactivity clock, registered seed creators, blockers, and optional live matches."""
    now = _as_utc(now) or datetime.now(timezone.utc)
    config = get_config(db, workspace)
    activity = inactivity_status(db, workspace, config, now=now)
    seeds = extract_registered_seeds(db, workspace)

    blockers: list[str] = []
    if not config.enabled:
        blockers.append("auto_sourcing_disabled")
    if activity["last_manual_source_at"] is None:
        blockers.append("no_manual_source_history")
    elif not activity["elapsed"]:
        blockers.append("recent_manual_source_activity")
    if not seeds:
        blockers.append("no_registered_creators")

    active_job = db.scalar(
        select(ProcessingJob.id)
        .join(Video)
        .where(
            Video.workspace_id == workspace,
            ProcessingJob.status.in_(["queued", "running", "interrupted"]),
        )
    )
    if active_job:
        blockers.append("processing_pending")

    discovered: list[dict] = []
    if discover and seeds:
        discovered = discover_related_youtube_videos(
            seeds,
            known_identities=known_youtube_identities(db, workspace),
            limit=max(6, int(config.max_videos_per_run) * 3),
            metadata_fetcher=metadata_fetcher,
            rss_fetcher=rss_fetcher,
            search_fetcher=search_fetcher,
        )

    return {
        "config": serialize_config(config),
        "activity": activity,
        "ready": not blockers,
        "blockers": blockers,
        "seed_creators": seeds,
        "discovered_videos": discovered,
        "runs": recent_runs(db, workspace, limit=10),
    }


def run_auto_sourcing(
    factory,
    workspace: str,
    *,
    dry_run: bool = True,
    force_run: bool = False,
    now: datetime | None = None,
    metadata_fetcher: Callable[[str], dict] | None = None,
    rss_fetcher: Callable[[str], list[dict]] | None = None,
    search_fetcher: Callable[[str], list[dict]] | None = None,
) -> dict:
    """Execute one inactivity-triggered YouTube discovery & retrieval pass with full audit log."""
    now = _as_utc(now) or datetime.now(timezone.utc)
    with factory() as db:
        config = get_config(db, workspace)
        activity = inactivity_status(db, workspace, config, now=now)
        seeds = extract_registered_seeds(db, workspace)
        known = known_youtube_identities(db, workspace)
        active_job = db.scalar(
            select(ProcessingJob.id)
            .join(Video)
            .where(
                Video.workspace_id == workspace,
                ProcessingJob.status.in_(["queued", "running", "interrupted"]),
            )
        )
        cfg_snapshot = serialize_config(config)

    blockers: list[str] = []
    if not force_run:
        if not cfg_snapshot["enabled"]:
            blockers.append("auto_sourcing_disabled")
        if activity["last_manual_source_at"] is None:
            blockers.append("no_manual_source_history")
        elif not activity["elapsed"]:
            blockers.append("recent_manual_source_activity")
        if active_job:
            blockers.append("processing_pending")
    if not seeds:
        blockers.append("no_registered_creators")

    discovered: list[dict] = []
    acquired_video_ids: list[str] = []
    queued_job_ids: list[str] = []
    per_video_results: list[dict] = []

    if blockers:
        status = "blocked"
        rationale = "Blocked by: " + ", ".join(blockers)
    else:
        discovered = discover_related_youtube_videos(
            seeds,
            known_identities=known,
            limit=max(6, cfg_snapshot["max_videos_per_run"] * 3),
            metadata_fetcher=metadata_fetcher,
            rss_fetcher=rss_fetcher,
            search_fetcher=search_fetcher,
        )
        if not discovered:
            status = "no_candidates"
            rationale = "Searched registered YouTube creators/channels; no new unseen videos found."
        elif dry_run:
            status = "previewed"
            rationale = (
                f"Dry-run discovered {len(discovered)} new YouTube video(s) from "
                f"{len(seeds)} registered creator(s)/channel(s)."
            )
        else:
            batch_id = str(uuid4())
            target_count = cfg_snapshot["max_videos_per_run"]
            for idx, item in enumerate(discovered, 1):
                if len(acquired_video_ids) >= target_count:
                    break
                try:
                    with factory() as session:
                        res = link_import.import_row(
                            session,
                            workspace,
                            batch_id,
                            "auto_source",
                            (
                                idx,
                                item["url"],
                                item.get("creator") or "",
                                item.get("niche") or "",
                                "",
                            ),
                            queue=cfg_snapshot["auto_queue_clipping"],
                            youtube_approved=cfg_snapshot["auto_approve_youtube_download"],
                            auto_rights=cfg_snapshot["auto_record_rights"],
                        )
                except Exception as exc:
                    res = {"status": "failed", "detail": str(exc)[:300]}
                per_video_results.append({**item, "import_result": res})
                if res.get("video_id"):
                    acquired_video_ids.append(res["video_id"])
                if res.get("job_id"):
                    queued_job_ids.append(res["job_id"])
                if res.get("status") == "needs_media" and len(per_video_results) >= target_count:
                    break

            if acquired_video_ids:
                status = "retrieved"
                rationale = (
                    f"Auto-sourced {len(acquired_video_ids)} YouTube video(s) and queued "
                    f"{len(queued_job_ids)} clipping job(s)."
                )
            else:
                status = "needs_media" if any(
                    r["import_result"].get("status") == "needs_media" for r in per_video_results
                ) else "failed"
                rationale = (
                    f"Registered {len(per_video_results)} discovered YouTube video(s); "
                    "enable direct YouTube download approval to retrieve automatically."
                    if status == "needs_media"
                    else "Auto-sourcing retrieval failed for all discovered candidates."
                )

    last_manual_dt = (
        datetime.fromisoformat(activity["last_manual_source_at"])
        if activity["last_manual_source_at"]
        else None
    )
    with factory() as db:
        run_row = AutoSourcingRun(
            workspace_id=workspace,
            triggered_at=now,
            dry_run=dry_run,
            forced=force_run,
            status=status,
            inactivity_days=cfg_snapshot["inactivity_days"],
            last_manual_source_at=last_manual_dt,
            elapsed_hours=activity["elapsed_hours"],
            seed_creators_json=seeds,
            discovered_videos_json=discovered,
            acquired_video_ids_json=acquired_video_ids,
            queued_job_ids_json=queued_job_ids,
            rationale=rationale[:500],
        )
        db.add(run_row)
        db.commit()
        serialized = serialize_run(run_row)

    return {
        "run": serialized,
        "config": cfg_snapshot,
        "activity": activity,
        "blockers": blockers,
        "seed_creators": seeds,
        "discovered_videos": discovered,
        "results": per_video_results,
    }
