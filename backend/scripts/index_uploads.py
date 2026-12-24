"""Index existing uploads using verified paths. No file changes or external requests."""
import argparse
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text

from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.models import SourceEntry, Video
from app.services.source_registry import register
from app.services.video_service import UPLOAD_DIR


def index_uploads(db, root: Path, *, apply=False):
    root = root.resolve()
    counts = {"indexed": 0, "duplicates": 0, "missing_or_changed": 0}
    batch = str(uuid4())
    videos = db.execute(select(Video.id, Video.workspace_id, Video.stored_filename,
                               Video.file_size_bytes).where(
        ~select(SourceEntry.id).where(SourceEntry.video_id == Video.id,
                                      SourceEntry.method == "upload").exists()
    ).order_by(Video.created_at, Video.id)).all()
    db.rollback()
    for n, (video_id, workspace, name, size) in enumerate(videos, 1):
        path = root / name
        if path.parent != root or path.is_symlink() or not path.is_file():
            counts["missing_or_changed"] += 1
            continue
        before = path.stat()
        with path.open("rb") as stream:
            identity = "sha256:" + file_digest(stream, "sha256").hexdigest()
        after = path.stat()
        if (after.st_size != size or before.st_ino != after.st_ino
                or before.st_mtime_ns != after.st_mtime_ns):
            counts["missing_or_changed"] += 1
            continue
        if apply:
            db.execute(text("BEGIN IMMEDIATE"))
        video = db.get(Video, video_id)
        if (not video or video.workspace_id != workspace or video.stored_filename != name
                or video.file_size_bytes != size):
            counts["missing_or_changed"] += 1
            db.rollback()
            continue
        if db.scalar(select(SourceEntry.id).where(SourceEntry.video_id == video_id,
                                                  SourceEntry.method == "upload")):
            db.rollback()
            continue
        if apply:
            row = register(db, workspace, batch, "upload", n, identity, video=video)
            counts["duplicates"] += int(row.duplicate_of is not None)
            db.commit()
        else:
            db.rollback()
        counts["indexed"] += 1
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    init_db()
    with SessionLocal() as session:
        print("Applied" if args.apply else "Preview", index_uploads(session, UPLOAD_DIR, apply=args.apply))
