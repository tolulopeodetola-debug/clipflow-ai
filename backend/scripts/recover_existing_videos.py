import argparse
import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.models import Workspace, Video


BACKEND_DIR = Path(__file__).resolve().parents[1]

UPLOAD_DIR = BACKEND_DIR / "storage" / "uploads"

DEFAULT_WORKSPACE_NAME = "Default Workspace"
DEFAULT_WORKSPACE_SLUG = "default"

ALLOWED_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".webm",
}


def recover_existing_videos(dry_run: bool = False):
    if not UPLOAD_DIR.is_dir():
        raise RuntimeError(
            f"Upload directory not found: {UPLOAD_DIR}"
        )

    init_db()

    recovered = 0
    skipped = 0
    invalid = 0

    with SessionLocal() as db:
        try:
            workspace = db.scalar(
                select(Workspace).where(
                    Workspace.slug == DEFAULT_WORKSPACE_SLUG
                )
            )

            if workspace is None:
                workspace = Workspace(
                    name=DEFAULT_WORKSPACE_NAME,
                    slug=DEFAULT_WORKSPACE_SLUG,
                )

                db.add(workspace)
                db.flush()

                print("Default workspace prepared.")

            else:
                print("Existing default workspace found.")

            for video_path in sorted(UPLOAD_DIR.iterdir()):

                if not video_path.is_file():
                    continue

                if video_path.is_symlink():
                    print(f"Skipping symbolic link: {video_path.name}")
                    invalid += 1
                    continue

                if video_path.suffix.lower() not in ALLOWED_EXTENSIONS:
                    print(f"Skipping unsupported file: {video_path.name}")
                    invalid += 1
                    continue

                try:
                    video_id = str(uuid.UUID(video_path.stem))

                except ValueError:
                    print(f"Skipping invalid UUID: {video_path.name}")
                    invalid += 1
                    continue

                existing_video = db.get(Video, video_id)

                if existing_video is not None:
                    if existing_video.stored_filename != video_path.name:
                        raise RuntimeError(
                            f"Video ID conflict: {video_id}"
                        )

                    print(f"Already registered: {video_path.name}")
                    skipped += 1
                    continue

                existing_filename = db.scalar(
                    select(Video).where(
                        Video.stored_filename == video_path.name
                    )
                )

                if existing_filename is not None:
                    raise RuntimeError(
                        f"Stored filename conflict: {video_path.name}"
                    )

                file_stat = video_path.stat()

                if file_stat.st_size == 0:
                    print(f"Skipping empty file: {video_path.name}")
                    invalid += 1
                    continue

                mime_type, _ = mimetypes.guess_type(
                    video_path.name
                )

                approximate_created_at = datetime.fromtimestamp(
                    file_stat.st_mtime,
                    tz=timezone.utc,
                )

                video = Video(
                    id=video_id,
                    workspace_id=workspace.id,
                    original_filename=video_path.name,
                    stored_filename=video_path.name,
                    file_size_bytes=file_stat.st_size,
                    mime_type=mime_type,
                    duration_seconds=None,
                    source_type="recovered_upload",
                    status="uploaded",
                    created_at=approximate_created_at,
                    updated_at=datetime.now(timezone.utc),
                )

                db.add(video)
                db.flush()

                recovered += 1

                print(f"Prepared video: {video_id}")
                print(f"  Filename: {video_path.name}")
                print(f"  Size: {file_stat.st_size} bytes")
                print(f"  MIME type: {mime_type}")
                print("  Source: recovered_upload")

            if dry_run:
                db.rollback()
                print("\nDRY RUN: No records committed.")

            else:
                db.commit()
                print("\nRecovery transaction committed.")

        except Exception:
            db.rollback()
            raise

    print("\n--- RECOVERY SUMMARY ---")
    print(f"Videos prepared: {recovered}")
    print(f"Already registered: {skipped}")
    print(f"Invalid or unsupported: {invalid}")
    print(f"Dry run: {dry_run}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Recover existing uploaded videos."
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate recovery without committing records.",
    )

    args = parser.parse_args()

    recover_existing_videos(dry_run=args.dry_run)
