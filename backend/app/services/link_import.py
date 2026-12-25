"""Authorized batch acquisition. No provider credentials on direct file requests."""
import hashlib
from http.client import HTTPSConnection, HTTPException as TransportError
import ipaddress
import os
from pathlib import Path
import shutil
import socket
import ssl
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import ContentRightsEvidenceRecord, ProcessingJob, SourceEntry, Video
from app.services import drive_import, video_service
from app.services.local_inference import local_enabled
from app.services.processing_job_service import serialize_job
from app.services.source_registry import canonical, register
import os


def public_address(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or
                getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)):
            raise HTTPException(422, "Use a public HTTPS file host.")
    if not addresses:
        raise HTTPException(422, "File host unavailable.")
    return addresses[0][4][0]


def download(url, path):
    parts = urlsplit(url)
    host = parts.hostname
    if not url.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in url) or parts.netloc.lower() != host:
        raise HTTPException(422, "Use a valid HTTPS file URL without credentials or ports.")
    address = public_address(host)
    conn = HTTPSConnection(host, timeout=25, context=ssl.create_default_context())
    # Pin the vetted IP while preserving TLS hostname validation and Host.
    conn._create_connection = lambda *args, **kwargs: socket.create_connection((address, 443), timeout=25)
    try:
        conn.request("GET", urlunsplit(("", "", parts.path, parts.query, "")),
                     headers={"Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
                raise HTTPException(422, "Use a direct file URL without redirects or a login page.")
            suffix = Path(parts.path).suffix.lower()
            mime = next(k for k, v in drive_import.TYPES.items() if v == suffix)
            kind = response.headers.get_content_type()
            allowed = {mime, "application/octet-stream"}
            if suffix == ".m4v":
                allowed.add("video/mp4")
            if kind not in allowed:
                raise HTTPException(422, "The response is not a supported video file.")
            limit = video_service.MAX_FILE_SIZE
            expected = response.getheader("Content-Length")
            if expected is not None and (not expected.isdecimal() or not 0 < int(expected) <= limit):
                raise HTTPException(413, "Video must be between 1 byte and 2 GB.")
            deadline = time.monotonic() + 1200
            digest = hashlib.sha256()
            with path.open("xb") as out:
                while chunk := response.read(256 * 1024):
                    if time.monotonic() > deadline or out.tell() + len(chunk) > limit:
                        raise HTTPException(413, "Transfer exceeded the time or size limit.")
                    if shutil.disk_usage(path.parent).free < 512 * 1024 * 1024 + len(chunk):
                        raise HTTPException(507, "Insufficient storage for import.")
                    out.write(chunk)
                    digest.update(chunk)
                size = out.tell()
            if not size or (expected is not None and int(expected) != size):
                raise HTTPException(422, "Incomplete video transfer.")
            return mime, size, digest.hexdigest()
    finally:
        conn.close()


def acquire_file(db, workspace, entry_id, identity, url):
    root = video_service.UPLOAD_DIR
    if root.is_symlink():
        raise HTTPException(409, "Unsafe upload directory.")
    root.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=root) as directory:
            path = Path(directory) / "media.part"
            mime, size, digest = download(url, path)
            info = {"mimeType": mime, "name": "import-" + entry_id + drive_import.TYPES[mime]}
            return drive_import.save(db, workspace, entry_id, "", info, size, digest, path,
                                     drive_import.probe(path), source_identity=identity, provider="direct")
    except (OSError, TransportError, ValueError):
        raise HTTPException(502, "File transfer failed. Check that the HTTPS link is valid and accessible.") from None


def enqueue(db, workspace, video_id):
    db.execute(text("BEGIN IMMEDIATE"))
    video = db.scalar(select(Video).where(Video.workspace_id == workspace, Video.id == video_id))
    if not video:
        raise HTTPException(409, "Refresh the source library.")
    existing = db.scalar(select(ProcessingJob).where(ProcessingJob.video_id == video_id)
                         .order_by(ProcessingJob.created_at.desc()))
    if existing:
        return serialize_job(existing)
    if not local_enabled() or os.getenv("CLIPFLOW_TRANSCRIPTION_PROVIDER", "local").strip().lower() != "local":
        raise HTTPException(409, "File saved. Select local processing or start a job separately.")
    job = ProcessingJob(video_id=video_id, max_clips=5, status="queued", current_stage="pending", progress=0)
    db.add(job)
    db.flush()
    result = serialize_job(job)
    db.commit()
    return result


def ensure_import_rights(db, workspace: str, video_id: str, *, reference: str = "Operator confirmed rights on import") -> None:
    """Record operator-attested rights if the video has no active rights evidence yet."""
    existing = db.scalar(
        select(ContentRightsEvidenceRecord.id).where(
            ContentRightsEvidenceRecord.workspace_id == workspace,
            ContentRightsEvidenceRecord.video_id == video_id,
            ContentRightsEvidenceRecord.revoked.is_(False),
        )
    )
    if existing:
        return
    now = datetime.now(timezone.utc)
    db.execute(text("BEGIN IMMEDIATE"))
    db.add(
        ContentRightsEvidenceRecord(
            workspace_id=workspace,
            video_id=video_id,
            basis="creator_permission",
            evidence_reference=reference[:2000],
            verified_by="Workspace Owner",
            editing_allowed=True,
            redistribution_allowed=True,
            commercial_use_allowed=True,
            verified_at=now,
            created_at=now,
        )
    )
    db.commit()


def import_row(db, workspace, batch, method, row, queue, *, youtube_approved: bool = False, auto_rights: bool = False):
    number, link, creator, niche, media = row
    try:
        platform, identity = canonical(link)
    except ValueError:
        raise HTTPException(422, "Invalid source link.") from None
    if max(len(creator), len(niche)) > 200:
        raise HTTPException(422, "Creator or niche too long.")
    db.execute(text("BEGIN IMMEDIATE"))
    entry = db.scalar(select(SourceEntry).where(SourceEntry.workspace_id == workspace,
        SourceEntry.identity == identity, SourceEntry.duplicate_of.is_(None)))
    if not entry:
        entry = register(db, workspace, batch, method, number, link, creator, niche)
    else:
        if creator and not (entry.creator or "").strip():
            entry.creator = creator
        if niche and not (entry.niche or "").strip():
            entry.niche = niche
    entry_id, video_id = entry.id, entry.video_id
    db.commit()
    if video_id:
        return dict(status="existing", video_id=video_id, detail="Already linked. No new job created.")
    if platform in ("direct", "drive") and media and media != link:
        raise HTTPException(422, "A file source cannot be replaced with a different URL.")
    url = media or link
    try:
        kind, key = canonical(url)
    except ValueError:
        raise HTTPException(422, "Provide an HTTPS video file or Drive link.") from None
    if kind == "youtube" and not media:
        from app.services.youtube_import import resolve
        result = resolve(db, workspace, entry_id, identity, acquire_file, youtube_approved=youtube_approved)
        if result["status"] == "needs_media":
            return result
    elif kind == "drive":
        result = drive_import.acquire(db, workspace, entry_id, media_id=key.split(":")[1],
                                      source_identity=identity)
    elif kind == "direct":
        result = acquire_file(db, workspace, entry_id, identity, url)
    else:
        return dict(status="needs_media", detail="Reference saved. Add an authorized file or Drive URL alongside it.")
    if auto_rights and result.get("video_id"):
        ensure_import_rights(db, workspace, result["video_id"])
    if queue:
        try:
            job = enqueue(db, workspace, result["video_id"])
        except (HTTPException, ValueError):
            result["detail"] = "File saved. Check local processing settings and start the job from the library."
        else:
            result.update(status=job["status"], job_id=job["job_id"])
    return result
