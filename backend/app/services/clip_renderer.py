
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from fastapi import HTTPException

from app.services.caption_service import create_caption_file


BACKEND_DIR = Path(__file__).resolve().parents[2]

UPLOAD_DIR = BACKEND_DIR / "storage" / "uploads"
CANDIDATE_DIR = BACKEND_DIR / "storage" / "candidates"
CLIP_DIR = BACKEND_DIR / "storage" / "clips"

CLIP_DIR.mkdir(parents=True, exist_ok=True)


def get_ffmpeg_binary():
    """
    Resolve the FFmpeg executable.

    FFMPEG_BINARY can override the executable path.
    On this Mac, prefer the Homebrew ffmpeg-full build
    because it includes libass.
    """
    configured_binary = os.getenv("FFMPEG_BINARY")

    if configured_binary:
        return configured_binary

    mac_full_build = Path(
        "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
    )

    if mac_full_build.exists():
        return str(mac_full_build)

    system_binary = shutil.which("ffmpeg")

    if system_binary:
        return system_binary

    raise HTTPException(
        status_code=500,
        detail=(
            "FFmpeg was not found. Install FFmpeg with libass "
            "or configure FFMPEG_BINARY."
        ),
    )


def escape_ass_filter_path(path: Path) -> str:
    """
    Escape a filesystem path for FFmpeg's ASS filter argument.
    """
    value = path.resolve().as_posix()

    value = value.replace("\\", "\\\\")
    value = value.replace(":", "\\:")
    value = value.replace("'", "\\'")
    value = value.replace(",", "\\,")
    value = value.replace("[", "\\[")
    value = value.replace("]", "\\]")

    return value


def workspace_watermark(video_id):
    """Look up a brand only for the workspace owning the source video."""
    raw = os.getenv("CLIPFLOW_WATERMARKS", "").strip()
    if not raw:
        return None

    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models import Video, Workspace

    try:
        brands = json.loads(raw)
    except ValueError:
        raise ValueError("Invalid workspace branding JSON.") from None
    if not isinstance(brands, dict):
        raise ValueError("Workspace branding must be a JSON object.")
    with SessionLocal() as db:
        slug = db.execute(
            select(Workspace.slug).join(Video, Video.workspace_id == Workspace.id)
            .where(Video.id == video_id)
        ).scalar_one()
    return brands.get(slug)


def vertical_filter(caption_path, watermark=None):
    # Fit the display aspect ratio (including anamorphic sources) to even pixels.
    filters = [
        "scale=w='max(2,trunc(min(720,1280*dar)/2)*2)':"
        "h='max(2,trunc(min(1280,720/dar)/2)*2)':flags=lanczos",
        "setsar=1",
        "pad=720:1280:(ow-iw)/2:(oh-ih)/2:black",
    ]
    if watermark is not None:
        if (not isinstance(watermark, str) or not watermark.strip()
                or not re.fullmatch(r"[A-Za-z0-9 @._-]{1,24}", watermark)):
            raise ValueError("Invalid workspace watermark. Use 1–24 safe handle characters.")
        filters.append(
            f"drawtext=text='{watermark}':expansion=none:fontsize=22:"
            "fontcolor=white@0.85:box=1:boxcolor=black@0.45:boxborderw=8:x=48:y=100"
        )
    filters.extend([f"ass=filename='{escape_ass_filter_path(caption_path)}'", "format=yuv420p"])
    return ",".join(filters)


def render_clip(
    video_id: str,
    candidate_id: str,
    platform: str = "vertical",
):
    try:
        video_id = str(uuid.UUID(video_id))
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    candidate_path = CANDIDATE_DIR / f"{video_id}.json"

    if not candidate_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Candidates not found. Detect moments first.",
        )

    with candidate_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    candidate = next(
        (
            item for item in data.get("candidates", [])
            if item.get("candidate_id") == candidate_id
        ),
        None,
    )

    if not candidate:
        raise HTTPException(
            status_code=404,
            detail="Candidate not found.",
        )

    video_matches = list(UPLOAD_DIR.glob(f"{video_id}.*"))

    if not video_matches:
        raise HTTPException(
            status_code=404,
            detail="Original video not found.",
        )

    try:
        start = float(candidate["start"])
        end = float(candidate["end"])
        video_duration = float(data["video_duration_seconds"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=422,
            detail="Candidate timestamps are missing or invalid.",
        )

    duration = end - start

    if start < 0 or duration <= 0 or end > video_duration:
        raise HTTPException(
            status_code=422,
            detail="Candidate timestamps are invalid.",
        )

    source_path = video_matches[0]

    # Generate word-timed ASS captions before rendering.
    caption_result = create_caption_file(
        video_id=video_id,
        candidate_id=candidate_id,
        platform=platform,
    )

    caption_path = Path(caption_result["caption_file"])

    if not caption_path.exists():
        raise HTTPException(
            status_code=500,
            detail="Caption generation did not produce an ASS file.",
        )

    ffmpeg_binary = get_ffmpeg_binary()

    output_path = CLIP_DIR / f"{candidate_id}.mp4"

    temporary_output_path = (
        CLIP_DIR / f"{candidate_id}_rendering.mp4"
    )

    temporary_output_path.unlink(missing_ok=True)

    watermark = workspace_watermark(video_id)
    video_filter = vertical_filter(caption_path, watermark)

    command = [
        ffmpeg_binary,
        "-y",
        "-ss", str(start),
        "-i", str(source_path),
        "-t", str(duration),
        "-vf", video_filter,
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(temporary_output_path),
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=900,
        )

        if result.returncode != 0:
            temporary_output_path.unlink(missing_ok=True)

            raise HTTPException(
                status_code=422,
                detail=(
                    "FFmpeg captioned rendering failed: "
                    f"{result.stderr[-3000:]}"
                ),
            )

        if not temporary_output_path.exists():
            raise HTTPException(
                status_code=500,
                detail="FFmpeg completed without producing an output file.",
            )

        if temporary_output_path.stat().st_size == 0:
            temporary_output_path.unlink(missing_ok=True)

            raise HTTPException(
                status_code=500,
                detail="FFmpeg produced an empty output file.",
            )

        # Replace the final output only after successful rendering.
        temporary_output_path.replace(output_path)

        return {
            "video_id": video_id,
            "candidate_id": candidate_id,
            "title": candidate["title"],
            "start": start,
            "end": end,
            "duration_seconds": round(duration, 2),
            "clip_filename": output_path.name,
            "clip_path": str(output_path),
            "file_size_bytes": output_path.stat().st_size,
            "resolution": "720x1280",
            "watermark_applied": watermark is not None,
            "video_codec": "h264",
            "audio_codec": "aac",
            "captions": {
                "status": caption_result["status"],
                "caption_file": caption_result["caption_file"],
                "word_count": caption_result["word_count"],
                "caption_event_count": (
                    caption_result["caption_event_count"]
                ),
                "group_size": caption_result["group_size"],
                "maximum_lines": caption_result["maximum_lines"],
                "platform": caption_result["platform"],
                "burned_in": True,
            },
            "status": "rendered_with_captions",
        }

    except subprocess.TimeoutExpired:
        temporary_output_path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=408,
            detail="Captioned clip rendering timed out.",
        )

    except FileNotFoundError:
        temporary_output_path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=500,
            detail=f"FFmpeg executable not found: {ffmpeg_binary}",
        )

    except HTTPException:
        raise

    except Exception:
        temporary_output_path.unlink(missing_ok=True)
        raise
