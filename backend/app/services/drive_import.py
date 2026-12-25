"""Operator-requested Drive blob imports. Never fetch arbitrary URLs."""
from contextlib import suppress
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import SourceEntry, Video
from app.services import video_service
from app.services.source_registry import register

TYPES = {"video/mp4": ".mp4", "video/quicktime": ".mov",
         "video/webm": ".webm", "video/x-m4v": ".m4v"}
FIELDS = "id,name,mimeType,size,sha256Checksum,trashed,capabilities(canDownload)"


def configured():
    return (os.getenv("CLIPFLOW_DRIVE_IMPORT") == "1"
            and bool(os.getenv("CLIPFLOW_DRIVE_ACCESS_TOKEN", "").strip()))


def check_response(response):
    if response.status_code == 401:
        raise HTTPException(401, "Drive authorization expired. Renew access before retrying.")
    if response.status_code in (403, 404):
        raise HTTPException(403, "Drive access or download permission unavailable.")
    if response.status_code == 429:
        raise HTTPException(429, "Drive quota reached. Retry later.")
    if response.status_code not in (200, 206):
        raise HTTPException(502, "Drive request failed. Check access and retry.")


def metadata(client, url, file_id):
    response = client.get(url, params={"fields": FIELDS, "supportsAllDrives": "true"})
    check_response(response)
    info = response.json()
    if (not isinstance(info, dict) or info.get("id") != file_id or info.get("trashed") is not False
            or not isinstance(info.get("capabilities"), dict)
            or info["capabilities"].get("canDownload") is not True):
        raise HTTPException(403, "Drive has not confirmed permission to download this file.")
    if info.get("mimeType") not in TYPES:
        raise HTTPException(422, "Choose a supported video file, not a folder or shortcut.")
    if not re.fullmatch(r"[0-9]{1,20}", str(info.get("size"))):
        raise HTTPException(422, "Drive did not provide a valid file size.")
    size = int(info["size"])
    if not 0 < size <= video_service.MAX_FILE_SIZE:
        raise HTTPException(413, "The video must be nonempty and no larger than 2 GB.")
    digest = info.get("sha256Checksum")
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise HTTPException(422, "Drive did not provide a verifiable file checksum.")
    return info, size, digest


def transfer(client, url, path, size, digest):
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise HTTPException(409, "Unsafe staging location.")
    offset = path.stat().st_size if path.exists() else 0
    if offset > size:
        raise HTTPException(409, "Invalid partial file size.")
    if offset < size:
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with client.stream("GET", url, params={"alt": "media", "supportsAllDrives": "true"},
                           headers=headers) as response:
            check_response(response)
            if response.status_code == 206:
                if response.headers.get("content-range") != f"bytes {offset}-{size-1}/{size}":
                    raise HTTPException(502, "Drive returned an invalid byte range.")
            elif offset:
                # A full response can safely replace our own incomplete transfer.
                offset = 0
            with path.open("ab" if offset else "wb") as out:
                for chunk in response.iter_bytes(chunk_size=256 * 1024):
                    if out.tell() + len(chunk) > size:
                        raise HTTPException(502, "Drive returned more bytes than expected.")
                    out.write(chunk)
    if path.stat().st_size != size:
        raise HTTPException(502, "Incomplete download. Retry to resume.")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        path.unlink()  # Only the corrupt staging file created for this transfer.
        raise HTTPException(422, "Checksum mismatch. Retry to download a fresh copy.")


def probe(path):
    try:
        result = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-format_whitelist", "mov,matroska,webm", "-select_streams", "V:0",
            "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path),
        ], capture_output=True, check=True, timeout=30)
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        duration = float(data["format"]["duration"])
        if min(stream["width"], stream["height"]) <= 0 or not math.isfinite(duration) or duration <= 0:
            raise ValueError
        return duration
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, OSError):
        raise HTTPException(422, "Could not validate the video. Check its format and ffprobe.") from None


def pending(db, workspace, entry_id):
    row = db.scalar(select(SourceEntry).where(SourceEntry.id == entry_id,
                    SourceEntry.workspace_id == workspace).execution_options(populate_existing=True))
    if not row or row.platform != "drive" or not re.fullmatch(r"drive:[A-Za-z0-9_-]{10,200}", row.identity or ""):
        raise HTTPException(404, "Drive reference not found.")
    if row.status != "blocked" or row.video_id:
        raise HTTPException(409, "This source is already linked or duplicated.")
    return row


def duplicate(db, workspace, digest):
    return db.scalar(select(SourceEntry.id).where(SourceEntry.workspace_id == workspace,
                     SourceEntry.identity == "sha256:" + digest, SourceEntry.method == "upload"))


def save(db, workspace, entry_id, file_id, info, size, digest, path, duration, *, source_identity=None, provider="drive"):

    db.execute(text("BEGIN IMMEDIATE"))
    row = db.scalar(select(SourceEntry).where(SourceEntry.id == entry_id,
        SourceEntry.workspace_id == workspace).execution_options(populate_existing=True))
    if (not row or row.status != "blocked" or row.video_id
            or row.identity != (source_identity or "drive:" + file_id) or duplicate(db, workspace, digest)):
        raise HTTPException(409, "Source changed or already imported. Refresh the registry.")
    video_id = str(uuid4())
    mime = info["mimeType"]
    filename = video_id + TYPES[mime]
    target = video_service.UPLOAD_DIR / filename
    name = Path(str(info.get("name") or filename)).name[:500] or filename
    video = Video(id=video_id, workspace_id=workspace, original_filename=name, stored_filename=filename,
                  source_type=provider, file_size_bytes=size, mime_type=mime,
                  duration_seconds=duration, status="uploaded")
    db.add(video)
    db.flush()
    register(db, workspace, str(uuid4()), "upload", 1, "sha256:" + digest, video=video)
    row.video_id, row.status = video_id, "linked"
    row.detail = f"Imported from {provider}. Verify source rights before use."
    os.link(path, target)
    try:
        db.commit()
    except Exception:
        db.rollback()
        target.unlink(missing_ok=True)
        raise
    with suppress(OSError):  # A committed import must not be retried on cleanup failure.
        path.unlink(missing_ok=True)
    return {"video_id": video_id, "status": "linked", "file_size_bytes": size,
            "duration_seconds": duration, "publishing_authorized": False}


def acquire(db, workspace, entry_id, *, media_id=None, source_identity=None):
    if not configured():
        raise HTTPException(503, "Drive import is disabled or requires server authorization.")
    file_id = media_id or pending(db, workspace, entry_id).identity.split(":")[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", file_id):
        raise HTTPException(422, "Invalid Drive file ID.")
    db.rollback()  # No database locks during provider access.
    url = "https://www.googleapis.com/drive/v3/files/" + file_id
    root = video_service.UPLOAD_DIR / ".drive-staging"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink():
        raise HTTPException(409, "Unsafe staging directory.")
    token = os.environ["CLIPFLOW_DRIVE_ACCESS_TOKEN"].strip()
    try:
        with (root / (entry_id + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with httpx.Client(headers={"Authorization": "Bearer " + token, "Accept-Encoding": "identity"},
                              timeout=30, follow_redirects=False, trust_env=False) as client:
                info, size, digest = metadata(client, url, file_id)
                if duplicate(db, workspace, digest):
                    raise HTTPException(409, "An identical file is registered. Link the existing upload instead.")
                db.rollback()
                path = root / f"{entry_id}-{digest}.part"
                transfer(client, url, path, size, digest)
            return save(db, workspace, entry_id, file_id, info, size, digest, path, probe(path), source_identity=source_identity)
    except BlockingIOError:
        raise HTTPException(409, "An import of this source is already running.") from None
    except (httpx.HTTPError, KeyError, ValueError, TypeError, OSError):
        raise HTTPException(502, "Drive import was interrupted. Retry to resume if available.") from None
