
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


def workspace_profile_settings(video_id, *, db=None) -> dict:
    """Load per-profile branding/render rules for the video's owning workspace (if present)."""
    try:
        from contextlib import nullcontext
        from sqlalchemy import select
        from app.db.session import SessionLocal
        from app.models import ContentProfile, Video

        ctx = nullcontext(db) if db is not None else SessionLocal()
        with ctx as session:
            profile = session.scalar(
                select(ContentProfile)
                .join(Video, Video.workspace_id == ContentProfile.workspace_id)
                .where(Video.id == video_id)
            )
            if profile is None:
                return {}
            return {
                "watermark_handle": profile.watermark_handle,
                "framing_mode": profile.framing_mode,
                "caption_style": profile.caption_style,
                "audio_loudnorm": bool(profile.audio_loudnorm),
            }
    except Exception:
        return {}


def workspace_watermark(video_id, *, db=None):
    """Look up a brand only for the workspace owning the source video."""
    profile_cfg = workspace_profile_settings(video_id, db=db)
    if profile_cfg.get("watermark_handle"):
        return profile_cfg["watermark_handle"]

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


def _validated_watermark(watermark):
    if watermark is None:
        return None
    if (not isinstance(watermark, str) or not watermark.strip()
            or not re.fullmatch(r"[A-Za-z0-9 @._-]{1,24}", watermark)):
        raise ValueError("Invalid workspace watermark. Use 1–24 safe handle characters.")
    return watermark


def _watermark_filter(watermark):
    valid = _validated_watermark(watermark)
    if valid is None:
        return None
    return (
        f"drawtext=text='{valid}':expansion=none:fontsize=22:"
        "fontcolor=white@0.85:box=1:boxcolor=black@0.45:boxborderw=8:x=48:y=100"
    )


def detect_speaker_center_ratio(
    source_path: Path,
    start: float,
    duration: float,
    *,
    samples: int = 5,
) -> float | None:
    """Sample frames in [start, start+duration] and return median face center X ratio in [0, 1]."""
    try:
        import cv2
        from statistics import median
    except Exception:
        return None

    cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not cascade_path.is_file():
        return None
    detector = cv2.CascadeClassifier(str(cascade_path))
    if detector.empty():
        return None

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        return None

    centers = []
    try:
        step = max(duration / max(samples, 1), 0.1)
        for idx in range(samples):
            ts = start + min(duration * 0.95, idx * step + step * 0.5)
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None or frame.shape[1] <= 0:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40))
            if len(faces) == 0:
                continue
            # Prefer largest detected face in frame
            x, _y, w, _h = max(faces, key=lambda rect: int(rect[2]) * int(rect[3]))
            centers.append((float(x) + float(w) / 2.0) / float(frame.shape[1]))
    finally:
        cap.release()

    if not centers:
        return None
    return max(0.0, min(1.0, float(median(centers))))


def vertical_filter(caption_path, watermark=None):
    # Fit the display aspect ratio (including anamorphic sources) to even pixels.
    filters = [
        "scale=w='max(2,trunc(min(720,1280*dar)/2)*2)':"
        "h='max(2,trunc(min(1280,720/dar)/2)*2)':flags=lanczos",
        "setsar=1",
        "pad=720:1280:(ow-iw)/2:(oh-ih)/2:black",
    ]
    wm = _watermark_filter(watermark)
    if wm:
        filters.append(wm)
    filters.extend([f"ass=filename='{escape_ass_filter_path(caption_path)}'", "format=yuv420p"])
    return ",".join(filters)


def build_render_filter_args(
    *,
    source_path: Path,
    start: float,
    duration: float,
    caption_path: Path,
    watermark=None,
    framing_mode: str = "pad",
) -> list[str]:
    """Build FFmpeg video filter args for pad, blur_fill, or smart_crop framing modes."""
    mode = (framing_mode or "pad").strip().lower()
    if mode not in {"pad", "blur_fill", "smart_crop"}:
        raise ValueError(f"Unsupported framing mode: {framing_mode}")

    wm = _watermark_filter(watermark)
    ass = f"ass=filename='{escape_ass_filter_path(caption_path)}'"

    if mode == "pad":
        return ["-vf", vertical_filter(caption_path, watermark)]

    if mode == "smart_crop":
        center = detect_speaker_center_ratio(source_path, start, duration)
        if center is not None:
            # Crop 9:16 window centered on detected speaker face, then scale to 720x1280.
            crop_expr = (
                f"crop=w='min(iw,trunc(ih*9/16/2)*2)':h='min(ih,trunc(iw*16/9/2)*2)':"
                f"x='max(0,min(iw-ow,trunc(iw*{center:.4f}-ow/2)))':"
                "y='trunc((ih-oh)/2)'"
            )
            chain = [crop_expr, "scale=720:1280:flags=lanczos", "setsar=1"]
            if wm:
                chain.append(wm)
            chain.extend([ass, "format=yuv420p"])
            return ["-vf", ",".join(chain)]
        # Fallback cleanly to blur_fill when no speaker face is detected.
        mode = "blur_fill"

    # blur_fill: zoomed Gaussian-blurred 720x1280 backdrop + crisp aspect-preserved foreground
    overlay_tail = [wm, ass, "format=yuv420p"] if wm else [ass, "format=yuv420p"]
    graph = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,"
        "boxblur=24:4,eq=brightness=-0.12[bgout];"
        "[fg]scale=w='max(2,trunc(min(720,1280*dar)/2)*2)':"
        "h='max(2,trunc(min(1280,720/dar)/2)*2)':flags=lanczos,setsar=1[fgout];"
        "[bgout][fgout]overlay=(W-w)/2:(H-h)/2," + ",".join(overlay_tail) + "[vout]"
    )
    return ["-filter_complex", graph, "-map", "[vout]", "-map", "0:a?"]


def render_clip(
    video_id: str,
    candidate_id: str,
    platform: str = "vertical",
    *,
    framing_mode: str | None = None,
    normalize_audio: bool | None = None,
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

    profile_cfg = workspace_profile_settings(video_id)
    watermark = workspace_watermark(video_id)
    env_framing = os.getenv("CLIPFLOW_FRAMING_MODE", "").strip().lower()
    effective_framing = (
        framing_mode
        or env_framing
        or profile_cfg.get("framing_mode")
        or "pad"
    ).strip().lower()
    env_loudnorm = os.getenv("CLIPFLOW_AUDIO_LOUDNORM")
    effective_loudnorm = (
        normalize_audio
        if normalize_audio is not None
        else (
            env_loudnorm.strip() == "1"
            if env_loudnorm is not None
            else bool(profile_cfg.get("audio_loudnorm", False))
        )
    )
    filter_args = build_render_filter_args(
        source_path=source_path,
        start=start,
        duration=duration,
        caption_path=caption_path,
        watermark=watermark,
        framing_mode=effective_framing,
    )

    command = [
        ffmpeg_binary,
        "-y",
        "-ss", str(start),
        "-i", str(source_path),
        "-t", str(duration),
        *filter_args,
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
    ]
    if effective_loudnorm:
        command.extend(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"])
    command.extend([
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(temporary_output_path),
    ])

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
            "framing_mode": effective_framing,
            "audio_normalized": effective_loudnorm,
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
