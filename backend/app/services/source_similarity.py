"""Read-only review hints. A source match cannot decide clip originality."""
import subprocess
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from app.models import SourceEntry, Video
from app.services import video_service
from app.services.drive_import import probe

LIMIT = 8


def fingerprint(filename):
    root = video_service.UPLOAD_DIR
    path = root / filename
    try:
        if Path(filename).name != filename or path.is_symlink() or not path.is_file():
            return None
        stat = path.stat()
        return sample(path, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    except (HTTPException, OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=128)
def sample(path, inode, size, modified):
    duration = probe(path)
    frames = []
    for fraction in (.1, .3, .5, .7, .9):
        pixels = subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
            "-format_whitelist", "mov,matroska,webm", "-ss", str(duration * fraction),
            "-i", str(path), "-map", "0:V:0", "-frames:v", "1", "-vf",
            "scale=17:16:flags=area,format=gray", "-f", "rawvideo", "pipe:1",
        ], check=True, capture_output=True, timeout=4).stdout
        if len(pixels) != 272 or max(pixels) - min(pixels) < 30:
            frames.append(None)
            continue
        gradients = [pixels[i] - pixels[i+1] for i in range(271) if i % 17 != 16]
        frames.append(sum(1 << i for i, g in enumerate(gradients) if g > 0)
                      if sum(abs(g) >= 6 for g in gradients) >= 25 else None)
    return (duration, frames) if sum(f is not None for f in frames) >= 3 else None


def compare(a, b):
    if not a or not b:
        return None
    if abs(a[0] - b[0]) > .03 * max(a[0], b[0]):
        return False
    distances = [(x ^ y).bit_count() for x, y in zip(a[1], b[1])
                 if x is not None and y is not None]
    if len(distances) < 3:
        return None
    return sum(d <= 32 for d in distances) >= max(3, len(distances) - 1)


def scan(db, video):
    rows = db.execute(select(Video.id, Video.original_filename, Video.stored_filename,
                             SourceEntry.identity).outerjoin(SourceEntry, (
        (SourceEntry.video_id == Video.id) & (SourceEntry.workspace_id == Video.workspace_id)
        & (SourceEntry.method == "upload"))).where(Video.workspace_id == video.workspace_id)
        .order_by(Video.created_at.desc(), Video.id)).all()
    digest = next((r.identity for r in rows if r.id == video.id), None)
    filename, current = video.stored_filename, video.id
    db.rollback()
    matches, candidates = [], []
    for row in rows:
        if row.id == current:
            continue
        if digest and digest.startswith("sha256:") and row.identity == digest:
            matches.append(dict(video_id=row.id, name=row.original_filename, reason="exact"))
        else:
            candidates.append(row)
    reference = fingerprint(filename) if candidates else None
    compared = 0
    if reference:
        for row in candidates[:LIMIT]:
            similar = compare(reference, fingerprint(row.stored_filename))
            compared += int(similar is not None)
            if similar:
                matches.append(dict(video_id=row.id, name=row.original_filename, reason="visual"))
    return dict(matches=matches, compared=compared, unchecked=len(candidates)-compared)
