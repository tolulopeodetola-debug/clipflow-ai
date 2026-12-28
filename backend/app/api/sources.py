import json
from fastapi import Form, Header
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import sessionmaker
from app.services.link_import import import_row
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool
from app.services import drive_import, youtube_discovery
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.operator import owner, source, utc
from app.db.session import get_db
from app.models import SourceEntry, SourceObservation
from app.services import source_observations as observations_service
from app.services.source_registry import (
    MAX_BYTES,
    MAX_ROWS,
    parse_link_list,
    parse_link_rows,
    register,
    spreadsheet,
)
from app.services.video_service import get_default_workspace

router = APIRouter(prefix="/api/v1/sources", tags=["Source registry"])


class Links(BaseModel):
    links: list[str] = Field(min_length=1, max_length=MAX_ROWS)
    creator: str = Field(default="", max_length=200)
    niche: str = Field(default="", max_length=200)


def display(row):
    return {"id": row.id, "video_id": row.video_id, "batch_id": row.batch_id,
            "row": row.row_number, "method": row.method, "platform": row.platform,
            "identity": row.identity, "creator": row.creator, "niche": row.niche,
            "status": row.status, "detail": row.detail, "duplicate_of": row.duplicate_of,
            "created_at": utc(row.created_at)}


def batch(db, method, rows):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = get_default_workspace(db)
    batch_id = str(uuid4())
    results = [display(register(db, workspace.id, batch_id, method, *row)) for row in rows]
    db.commit()
    return {"batch_id": batch_id, "rows": results}


@router.post("/links")
def import_links(body: Links, db: Session = Depends(get_db)):
    expanded = parse_link_list(body.links)
    if not 1 <= len(expanded) <= MAX_ROWS:
        raise HTTPException(422, f"Provide between 1 and {MAX_ROWS} links.")
    return batch(db, "paste", [(i, link, body.creator.strip(), body.niche.strip())
                                for i, link in enumerate(expanded, 1)])


@router.post("/excel")
def import_excel(file: UploadFile, db: Session = Depends(get_db)):
    try:
        rows = spreadsheet(file.file.read(MAX_BYTES + 1))
    except (ValueError, ParseError, KeyError, RuntimeError, BadZipFile, EOFError) as exc:
        raise HTTPException(422, "Use a valid .xlsx with up to 500 rows and 2 MB.") from exc
    finally:
        file.file.close()
    return batch(db, "excel", rows)


@router.get("")
def browse(page: int = Query(1, ge=1), creator: str = "", niche: str = "",
           registered_from: date | None = None, registered_to: date | None = None,
           db: Session = Depends(get_db)):
    query = select(SourceEntry).where(SourceEntry.workspace_id == owner(db))
    if registered_from and registered_to and registered_from > registered_to:
        raise HTTPException(422, "Start date must not follow end date.")
    if registered_from:
        query = query.where(SourceEntry.created_at >= registered_from)
    if registered_to and registered_to < date.max:
        query = query.where(SourceEntry.created_at < registered_to + timedelta(days=1))
    if creator.strip():
        query = query.where(SourceEntry.creator.icontains(creator.strip(), autoescape=True))
    if niche.strip():
        query = query.where(SourceEntry.niche.icontains(niche.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(SourceEntry.created_at.desc(), SourceEntry.id)
                      .offset((page - 1) * 20).limit(20))
    return {"total": total, "rows": [display(row) for row in rows]}


@router.put("/{entry_id}/video/{video_id}")
def attach(entry_id: UUID, video_id: UUID, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    video = source(db, video_id)
    row = db.scalar(select(SourceEntry).where(SourceEntry.workspace_id == video.workspace_id,
                                             SourceEntry.id == str(entry_id)))
    if not row or row.status != "blocked" or row.video_id:
        raise HTTPException(409, "Refresh and select an unlinked source.")
    if db.scalar(select(SourceEntry.id).where(SourceEntry.video_id == video.id,
                                              SourceEntry.method != "upload")):
        raise HTTPException(409, "This video is already linked to another source.")
    row.video_id, row.status = video.id, "linked"
    row.detail = "Local upload linked. Verify permissions under Source rights."
    result = display(row)
    db.commit()
    return result


@router.get("/youtube")
def youtube_status():
    return {"configured": youtube_discovery.configured(), "automatic_download": False}


class CreatorSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    creator: str = Field(min_length=1, max_length=200)
    start: date | None = None
    end: date | None = None
    order: Literal["date", "viewCount"] = "date"
    use_quota: StrictBool


@router.post("/youtube/search")
def youtube_search(body: CreatorSearch, db: Session = Depends(get_db)):
    if not body.use_quota:
        raise HTTPException(422, "Confirm use of YouTube API quota before searching.")
    result = youtube_discovery.search(body.creator, body.start, body.end, body.order)
    ids = ["youtube:" + v["id"] for v in result["videos"]]
    known = set(db.scalars(select(SourceEntry.identity).where(
        SourceEntry.workspace_id == owner(db), SourceEntry.identity.in_(ids)))) if ids else set()
    for item in result["videos"]:
        item["registered"] = "youtube:" + item["id"] in known
    return {**result, "retrieved_at": datetime.now(timezone.utc), "order": body.order,
            "automatic_download": False, "publishing_authorized": False}


class DriveConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    authorized: StrictBool


@router.get("/drive")
def drive_status():
    return {"configured": drive_import.configured(), "max_bytes": drive_import.video_service.MAX_FILE_SIZE}


@router.post("/{entry_id}/drive")
def import_drive(entry_id: UUID, body: DriveConsent, db: Session = Depends(get_db)):
    if not body.authorized:
        raise HTTPException(422, "Confirm permission to acquire this source first.")
    return drive_import.acquire(db, owner(db), str(entry_id))


@router.post("/{video_id}/similarity")
def similarity(video_id: UUID, db: Session = Depends(get_db)):
    from app.services.source_similarity import scan
    return scan(db, source(db, video_id))


class ObservationBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["trend_data", "historical_analytics", "audience_profile"]
    citation: str = Field(min_length=3, max_length=100, pattern=r"^[\w .()/:-]+$")
    description: str = Field(min_length=12, max_length=800)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    expected_version: int = Field(ge=0, strict=True)
    confirmed: StrictBool


@router.get("/{video_id}/observations")
def observations(video_id: UUID, db: Session = Depends(get_db)):
    video = source(db, video_id)
    now = datetime.now(timezone.utc)
    return {"max_days": observations_service.MAX_DAYS, "rows": [
        dict(id=row.id, kind=row.kind, version=row.version, citation=row.citation,
             description=row.description, observed_at=utc(row.observed_at),
             expires_at=utc(row.expires_at), withdrawn_at=utc(row.withdrawn_at),
             active=observations_service.active(row, now))
        for row in observations_service.latest(db, video)]}


@router.post("/{video_id}/observations")
def record_observation(video_id: UUID, body: ObservationBody, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    video = source(db, video_id)
    now = datetime.now(timezone.utc)
    start, end = body.observed_at.astimezone(timezone.utc), body.expires_at.astimezone(timezone.utc)
    if not body.confirmed or not start <= now < end or (
            end - start > timedelta(days=observations_service.MAX_DAYS[body.kind])):
        raise HTTPException(422, "Confirm a current observation within its allowed date range.")
    if any(part in (body.description + " " + body.citation).lower()
           for part in ("://", "bearer ", "access_token", "api_key", "sk-", "@", "\n")):
        raise HTTPException(422, "Use a plain report identifier and non-sensitive summary.")
    version = next((row.version for row in observations_service.latest(db, video)
                    if row.kind == body.kind), 0)
    if version != body.expected_version:
        raise HTTPException(409, "Observation changed. Refresh before saving.")
    row = SourceObservation(video_id=video.id, kind=body.kind, version=version+1,
                            citation=body.citation, description=body.description,
                            observed_at=start, expires_at=end, recorded_at=now)
    db.add(row)
    db.commit()
    return {"id": row.id, "version": row.version}


@router.put("/{video_id}/observations/{observation_id}/withdraw")
def withdraw_observation(video_id: UUID, observation_id: UUID, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    video = source(db, video_id)
    row = next((r for r in observations_service.latest(db, video) if r.id == str(observation_id)), None)
    if not row or row.withdrawn_at:
        raise HTTPException(409, "Observation changed. Refresh before withdrawing.")
    row.withdrawn_at = datetime.now(timezone.utc)
    row.version += 1
    db.commit()
    return {"active": False}


@router.get("/niche-ranking")
def niche_ranking(db: Session = Depends(get_db)):
    """Rank workspace niches from registered sources, trend observations, and verified metrics."""
    from collections import defaultdict
    from statistics import mean
    from app.models import MetricSnapshot, SourceEntry, Video

    workspace = owner(db)
    if not workspace:
        return {"as_of": utc(datetime.now(timezone.utc)), "niches": []}

    now = datetime.now(timezone.utc)
    source_counts: dict[str, int] = defaultdict(int)
    video_niches: dict[str, set[str]] = defaultdict(set)
    for entry in db.scalars(
        select(SourceEntry).where(
            SourceEntry.workspace_id == workspace,
            SourceEntry.niche.is_not(None),
        )
    ).all():
        clean = entry.niche.strip() if entry.niche else ""
        if clean:
            source_counts[clean] += 1
            if entry.video_id:
                video_niches[entry.video_id].add(clean)

    trend_counts: dict[str, int] = defaultdict(int)
    for obs in db.scalars(
        select(SourceObservation)
        .join(Video)
        .where(
            Video.workspace_id == workspace,
            SourceObservation.kind == "trend_data",
            SourceObservation.withdrawn_at.is_(None),
        )
    ).all():
        if observations_service.active(obs, now):
            for niche in video_niches.get(obs.video_id, ()):
                trend_counts[niche] += 1

    perf: dict[str, list[MetricSnapshot]] = defaultdict(list)
    for snap in db.scalars(
        select(MetricSnapshot).where(
            MetricSnapshot.workspace_id == workspace,
            MetricSnapshot.niche.is_not(None),
        )
    ).all():
        perf[snap.niche].append(snap)

    all_niches = set(source_counts) | set(trend_counts) | set(perf)
    rows = []
    for niche in all_niches:
        snaps = perf.get(niche, [])
        views_vals = [s.views for s in snaps if s.views is not None]
        ret_vals = [s.retention_pct for s in snaps if s.retention_pct is not None]
        avg_views = round(mean(views_vals), 1) if views_vals else None
        avg_ret = round(mean(ret_vals), 2) if ret_vals else None
        rows.append({
            "niche": niche,
            "registered_sources": source_counts.get(niche, 0),
            "active_trend_observations": trend_counts.get(niche, 0),
            "verified_snapshots": len(snaps),
            "avg_views": avg_views,
            "avg_retention_pct": avg_ret,
            "evidence_status": (
                "verified_metrics"
                if snaps
                else "trend_observed"
                if trend_counts.get(niche, 0) > 0
                else "sources_only"
            ),
        })
    rows.sort(
        key=lambda r: (
            r["avg_views"] is not None,
            r["avg_views"] or 0.0,
            r["active_trend_observations"],
            r["registered_sources"],
            r["niche"],
        ),
        reverse=True,
    )
    return {"as_of": utc(now), "niches": rows}


@router.post("/acquire", response_class=StreamingResponse,
             responses={200: {"content": {"application/x-ndjson": {}}}})
def acquire_sources(links: str = Form(""), creator: str = Form(""), niche: str = Form(""),
                    file: UploadFile | None = None, queue: bool = Form(False),
                    youtube_approved: bool = Form(False), auto_rights: bool = Form(False),
                    permission: str = Header("", alias="X-ClipFlow-Import"), db: Session = Depends(get_db)):
    """One row per line or comma-separated links, optional tab-separated media URL, or Excel columns A through D."""
    if permission != "authorized":
        raise HTTPException(403, "Confirm permission to retrieve the selected files.")
    if auto_rights:
        raise HTTPException(422, "Record documented rights separately for each video in Sources.")
    if bool(file) == bool(links.strip()):
        raise HTTPException(422, "Choose pasted links or one workbook.")
    if file:
        try:
            rows = spreadsheet(file.file.read(MAX_BYTES + 1), media=True)
        except (ValueError, ParseError, KeyError, RuntimeError, BadZipFile, EOFError, OSError):
            raise HTTPException(422, "Choose a valid .xlsx file with up to 500 rows and 2 MB.") from None
        finally:
            file.file.close()
    else:
        rows = parse_link_rows(links, creator, niche)
        if not 1 <= len(rows) <= MAX_ROWS or len(links.encode()) > MAX_BYTES:
            raise HTTPException(422, "Use up to 500 links and 2 MB.")
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = get_default_workspace(db).id
    db.commit()
    factory = sessionmaker(db.get_bind(), autoflush=False)
    batch_id = str(uuid4())
    method = "excel" if file else "paste"

    def results():
        for row in rows:
            try:
                with factory() as session:
                    result = import_row(
                        session,
                        workspace,
                        batch_id,
                        method,
                        row,
                        queue,
                        youtube_approved=youtube_approved,
                    )
            except HTTPException as exc:
                result = dict(status="failed", detail=exc.detail)
            except Exception:
                result = dict(status="failed", detail="Import interrupted. Check the library before retrying.")
            yield json.dumps(dict(result, row=row[0], total=len(rows), publishing_authorized=False)) + "\n"

    return StreamingResponse(results(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class AutoSourcingConfigBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: StrictBool | None = None
    inactivity_days: int | None = Field(default=None, ge=1, le=30, strict=True)
    max_videos_per_run: int | None = Field(default=None, ge=1, le=10, strict=True)
    auto_approve_youtube_download: StrictBool | None = None
    auto_queue_clipping: StrictBool | None = None
    auto_record_rights: StrictBool | None = None
    target_platforms: list[str] | None = Field(default=None, max_length=6)


class AutoSourcingRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: StrictBool = True
    force_run: StrictBool = False


@router.get("/auto-sourcing")
def auto_sourcing_status(discover: bool = Query(False), db: Session = Depends(get_db)):
    from app.services.auto_sourcing_service import evaluate_auto_sourcing

    workspace = owner(db)
    if not workspace:
        workspace = get_default_workspace(db).id
        db.commit()
    return evaluate_auto_sourcing(db, workspace, discover=discover)


@router.put("/auto-sourcing")
def auto_sourcing_update(body: AutoSourcingConfigBody, db: Session = Depends(get_db)):
    from app.services.auto_sourcing_service import serialize_config, update_config

    if body.auto_record_rights:
        raise HTTPException(422, "Automatic permission grants are disabled.")

    db.execute(text("BEGIN IMMEDIATE"))
    workspace = get_default_workspace(db).id
    record = update_config(db, workspace, **body.model_dump())
    result = serialize_config(record)
    db.commit()
    return result


@router.post("/auto-sourcing/run")
def auto_sourcing_trigger(body: AutoSourcingRunBody, db: Session = Depends(get_db)):
    from app.services.auto_sourcing_service import run_auto_sourcing

    workspace = owner(db)
    if not workspace:
        db.execute(text("BEGIN IMMEDIATE"))
        workspace = get_default_workspace(db).id
        db.commit()
    factory = sessionmaker(db.get_bind(), autoflush=False)
    return run_auto_sourcing(
        factory,
        workspace,
        dry_run=body.dry_run,
        force_run=body.force_run,
    )
