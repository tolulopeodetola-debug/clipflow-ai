"""Resolve YouTube IDs to authorized originals without using channel credentials."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from fastapi import HTTPException

from app.models import SourceEntry
from app.services import drive_import, video_service
from app.services.source_registry import canonical


def originals():
    return Path(os.getenv("CLIPFLOW_ORIGINALS_DIR") or Path.home() / "Movies" / "ClipFlow Originals")


def _safe_subprocess_env(directory: Path) -> dict[str, str]:
    """Minimal sanitized environment with ffmpeg/node tool dirs and zero secrets."""
    path_parts: list[str] = []
    for tool in ("ffmpeg", "ffprobe", "node"):
        found = shutil.which(tool)
        if found:
            parent = str(Path(found).parent)
            if parent not in path_parts:
                path_parts.append(parent)
    for fallback in ("/opt/homebrew/bin", "/usr/local/bin"):
        if os.path.isdir(fallback) and fallback not in path_parts:
            path_parts.append(fallback)
    path_parts.append(os.defpath)
    return {"HOME": str(directory), "PATH": os.pathsep.join(path_parts)}


def approvals_dir() -> Path:
    return video_service.BACKEND_DIR / "storage" / "youtube-approvals"


def record_approval(key: str, reason: str = "Operator confirmed direct YouTube download rights") -> Path:
    """Persist an operator-attested per-video approval record."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
        raise HTTPException(422, "Invalid YouTube video ID.")
    directory = approvals_dir()
    if directory.is_symlink() or directory.parent.is_symlink():
        raise HTTPException(409, "Unsafe approvals directory.")
    directory.mkdir(parents=True, exist_ok=True)
    record = directory / f"{key}.txt"
    if record.is_symlink():
        raise HTTPException(409, "Unsafe approval record.")
    if not record.exists():
        stamp = datetime.now(timezone.utc).isoformat()
        record.write_text(f"approved_at={stamp}\nreason={reason.strip()[:300]}\n", encoding="utf-8")
    return record


def fetch_video_metadata(key: str) -> dict:
    """Best-effort public metadata lookup via yt-dlp without downloading media."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
        return {}
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        args = [
            sys.executable, "-I", "-m", "yt_dlp",
            "--ignore-config", "--no-plugin-dirs", "--no-remote-components",
            "--no-playlist", "--no-cache-dir", "--no-warnings",
            "--skip-download", "--dump-single-json", "--socket-timeout", "15",
            "--", "https://www.youtube.com/watch?v=" + key,
        ]
        try:
            proc = subprocess.run(
                args, cwd=directory, env=_safe_subprocess_env(directory),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=25,
            )
            info = json.loads(proc.stdout.decode("utf-8", errors="replace"))
            if not isinstance(info, dict):
                return {}
            return {
                "title": str(info.get("title") or "").strip()[:200],
                "uploader": str(info.get("uploader") or info.get("channel") or "").strip()[:200],
                "channel_id": str(info.get("channel_id") or "").strip()[:64],
                "channel_url": str(info.get("channel_url") or "").strip()[:300],
                "duration": info.get("duration"),
            }
        except (OSError, subprocess.SubprocessError, ValueError):
            return {}


def local_match(key):
    root = originals()
    if not root.is_absolute() or root.is_symlink():
        raise HTTPException(409, "Check the originals folder configuration.")
    matches = [root / (key + ext) for ext in drive_import.TYPES.values()
               if os.path.lexists(root / (key + ext))]
    if len(matches) > 1:
        raise HTTPException(409, "Multiple originals match this ID. Keep one matching file in Originals.")
    if not matches:
        return None
    path = matches[0]
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise HTTPException(409, "Supply a regular original file, without aliases or links.")
    return path


def library_url(key):
    base = os.getenv("CLIPFLOW_YOUTUBE_ORIGINALS_BASE", "").strip()
    if not base:
        return None
    url = base.rstrip("/") + "/" + key + ".mp4"
    try:
        parts = urlsplit(base)
        if parts.query or parts.fragment or canonical(url)[0] != "direct":
            raise ValueError
    except ValueError:
        raise HTTPException(409, "Check the HTTPS originals library configuration.") from None
    return url


def approved(key):
    # Operator-managed per-video records of prior written YouTube approval.
    directory = approvals_dir()
    record = directory / (key + ".txt")
    return (not directory.is_symlink() and not record.is_symlink() and record.is_file()
            and 0 < record.stat().st_size <= 65536 and bool(record.read_bytes().strip()))


def fetch_approved(key, directory):
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", key) or not approved(key):
        raise HTTPException(403, "This ID has no recorded YouTube download approval.")
    path = directory / "source.mp4"
    max_bytes = str(video_service.MAX_FILE_SIZE)
    ffmpeg_bin = shutil.which("ffmpeg")
    node_bin = shutil.which("node")
    args = [
        sys.executable, "-I", "-m", "yt_dlp",
        "--ignore-config", "--no-plugin-dirs", "--no-remote-components",
        "--no-playlist", "--no-cache-dir", "--no-progress", "--no-warnings",
        "--no-overwrites", "--no-geo-bypass",
        "--socket-timeout", "20", "--retries", "2", "--extractor-retries", "2",
        "--match-filters", "availability=public & !is_live",
        "--max-filesize", max_bytes,
        "--merge-output-format", "mp4",
    ]
    if ffmpeg_bin:
        args.extend(["--ffmpeg-location", str(Path(ffmpeg_bin).parent)])
    if node_bin:
        args.extend(["--js-runtimes", f"node:{node_bin}"])
    else:
        args.append("--no-js-runtimes")
    fmt = (
        f"bestvideo[ext=mp4][height<=1080][vcodec^=avc1][filesize<={max_bytes}]"
        f"+bestaudio[ext=m4a]"
        f"/bestvideo[ext=mp4][height<=1080][filesize<={max_bytes}]+bestaudio[ext=m4a]"
        f"/best[ext=mp4][protocol=https][filesize<={max_bytes}]"
        f"/best[ext=mp4][filesize<={max_bytes}]"
    )
    args.extend(["-f", fmt, "-o", str(path), "--", "https://www.youtube.com/watch?v=" + key])
    try:
        subprocess.run(
            args, cwd=directory, env=_safe_subprocess_env(directory),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=1200,
        )
        if not path.is_file() or path.is_symlink():
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError):
        raise HTTPException(422, "Approved public MP4 unavailable. Supply the original file instead.") from None
    return path


def copy_original(source, directory):
    path = directory / ("source" + source.suffix)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or not 0 < before.st_size <= video_service.MAX_FILE_SIZE):
            raise HTTPException(422, "Choose a regular video file up to 2 GB.")
        if shutil.disk_usage(directory).free < before.st_size + 512 * 1024**2:
            raise HTTPException(507, "Insufficient space to copy this original.")
        with path.open("xb") as output:
            while chunk := stream.read(256 * 1024):
                if output.tell() + len(chunk) > before.st_size:
                    raise HTTPException(409, "File changed during import. Retry after copying finishes.")
                output.write(chunk)
        if path.stat().st_size != before.st_size or before.st_mtime_ns != os.fstat(stream.fileno()).st_mtime_ns:
            raise HTTPException(409, "File changed during import. Retry after copying finishes.")
    return path


def resolve(db, workspace, entry_id, identity, acquire_file, *, youtube_approved: bool = False):
    key = identity.removeprefix("youtube:")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
        raise HTTPException(422, "Invalid YouTube reference.")
    source = local_match(key)
    if not source:
        url = library_url(key)
        if url:
            return acquire_file(db, workspace, entry_id, identity, url)
        if youtube_approved and not approved(key):
            record_approval(key)
        if not approved(key):
            return {"status": "needs_media", "detail": (
                f"Reference saved. Add {key}.mp4 to the originals folder and retry, or confirm direct YouTube retrieval rights.")}
    root = video_service.UPLOAD_DIR
    if root.is_symlink():
        raise HTTPException(409, "Unsafe upload directory.")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        directory = Path(temp)
        path = copy_original(source, directory) if source else fetch_approved(key, directory)
        size = path.stat().st_size
        if not 0 < size <= video_service.MAX_FILE_SIZE:
            raise HTTPException(413, "Video must be between 1 byte and 2 GB.")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        mime = next(k for k, ext in drive_import.TYPES.items() if ext == path.suffix)
        meta = fetch_video_metadata(key) if not source else {}
        safe_title = re.sub(r"[^\w .()-]+", "", meta.get("title", "")).strip()[:80]
        display_name = f"{safe_title} [{key}]{path.suffix}" if safe_title else (key + path.suffix)
        info = {"name": display_name, "mimeType": mime}
        saved = drive_import.save(db, workspace, entry_id, "", info, size, digest, path,
                                  drive_import.probe(path), source_identity=identity,
                                  provider="originals" if source else "youtube")
        # Backfill creator on the SourceEntry if missing so inactivity auto-sourcing knows the channel.
        uploader = meta.get("uploader")
        if uploader:
            entry = db.get(SourceEntry, entry_id)
            if entry and not (entry.creator or "").strip():
                entry.creator = uploader
                db.commit()
        return saved
