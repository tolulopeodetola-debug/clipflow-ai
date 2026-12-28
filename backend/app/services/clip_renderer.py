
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


def local_audio(path, start, duration):
    """Mono PCM samples, bounded to the local edit interval. Missing audio is unknown."""
    import numpy as np
    try:
        result = subprocess.run([get_ffmpeg_binary(), "-nostdin", "-v", "error",
            "-ss", str(start), "-i", str(path), "-vn", "-t", str(min(duration, 180)),
            "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"],
            timeout=12, capture_output=True, check=True)
        return np.frombuffer(result.stdout, dtype="<i2").astype(float)
    except (subprocess.SubprocessError, ValueError, OSError):
        return np.array([])


def speaking_face(gray, following, faces, energy=None):
    """Prefer sustained lower-face motion over general motion or static face size."""
    import cv2
    import numpy as np
    largest = max(faces, key=lambda face: int(face[2])*int(face[3]))
    if not following or len(faces) < 2:
        return largest
    def activity(rect):
        x,y,w,h = map(int,rect)
        patches = [cv2.resize(frame[y:y+h,x:x+w],(48,48)) for frame in [gray,*following]]
        signal = []
        for before,after in zip(patches,patches[1:]):
            change = cv2.absdiff(before,after)
            cheeks = float(change[15:29,8:40].mean())
            lips = float(change[29:42,12:36].mean())
            signal.append(lips - 1.25*cheeks)
        if energy is not None and len(energy) == len(signal):
            if max(energy) < 180:
                return 0.0
            # Use motion coinciding with audible frames. A constant soundtrack adds no preference.
            return float(np.average(signal, weights=np.asarray(energy) + 1))
        return float(np.median(signal))
    scores = [(activity(rect),rect) for rect in faces]
    best, face = max(scores,key=lambda pair:pair[0])
    return face if best >= 4 else largest


def detect_speaker_center_ratio(
    source_path: Path,
    start: float,
    duration: float,
    *,
    samples: int = 5,
    audio=None,
) -> float | None:
    """Sample frames in [start, start+duration] and return median face center X ratio in [0, 1]."""
    try:
        import cv2
        from statistics import median
    except Exception:
        return None

    frontal_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    profile_path = Path(cv2.data.haarcascades) / "haarcascade_profileface.xml"
    frontal = cv2.CascadeClassifier(str(frontal_path)) if frontal_path.is_file() else None
    profile = cv2.CascadeClassifier(str(profile_path)) if profile_path.is_file() else None
    if (frontal is None or frontal.empty()) and (profile is None or profile.empty()):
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
            faces = ()
            if frontal is not None and not frontal.empty():
                faces = frontal.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40))
            if len(faces) == 0 and profile is not None and not profile.empty():
                faces = profile.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40))
            if len(faces) == 0:
                continue
            following = []
            if len(faces) > 1 and ts+.24 < start+duration:
                for _ in range(5):
                    ok, extra = cap.read()
                    if not ok or extra is None or extra.shape != frame.shape:
                        break
                    following.append(cv2.cvtColor(extra,cv2.COLOR_BGR2GRAY))
            energy = None
            if following and audio is not None and len(audio):
                import numpy as np
                fps = cap.get(cv2.CAP_PROP_FPS)
                if 1 <= fps <= 240:
                    pts = [round(8000*(ts-start+i/fps)) for i in range(len(following)+1)]
                    if pts[-1] <= len(audio):
                        energy = [float(np.sqrt(np.mean(audio[a:b]**2))) for a,b in zip(pts,pts[1:])]
                        if max(energy) < 180:
                            continue
            x, _y, w, _h = speaking_face(gray,following,faces,energy)
            centers.append((float(x) + float(w) / 2.0) / float(frame.shape[1]))
    finally:
        cap.release()

    if not centers:
        return None
    return max(0.0, min(1.0, float(median(centers))))


def detect_scene_cuts(
    source_path: Path,
    start: float,
    duration: float,
    *,
    sample_fps: float = 2.0,
    hist_correlation_threshold: float = 0.65,
    min_shot_seconds: float = 0.8,
) -> list[float]:
    """Detect shot boundaries (relative seconds in [0, duration]) via HSV histogram shifts."""
    if duration < min_shot_seconds * 2:
        return []
    try:
        import cv2
    except Exception:
        return []

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        return []

    cuts: list[float] = []
    prev_hist = None
    last_cut = 0.0
    step = 1.0 / max(sample_fps, 0.5)
    t = 0.0
    try:
        while t < duration:
            cap.set(cv2.CAP_PROP_POS_MSEC, (start + t) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                t += step
                continue
            small = cv2.resize(frame, (160, 90))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [24, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist, alpha=0, beta=1, norm_type=cv2.NORM_MINMAX)
            if prev_hist is not None:
                corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                if corr < hist_correlation_threshold and (t - last_cut) >= min_shot_seconds and (duration - t) >= min_shot_seconds:
                    cuts.append(round(t, 3))
                    last_cut = t
            prev_hist = hist
            t += step
    finally:
        cap.release()
    return cuts


def merge_similar_crop_segments(
    segments: list[dict],
    *,
    center_tolerance: float = 0.06,
    max_segments: int = 24,
) -> list[dict]:
    """ClipsAI-inspired segment merging: coalesce adjacent shots with near-identical crop centers."""
    if not segments:
        return []
    merged = [dict(segments[0])]
    for seg in segments[1:]:
        if abs(float(seg["center_x"]) - float(merged[-1]["center_x"])) <= center_tolerance:
            merged[-1]["end"] = seg["end"]
        else:
            merged.append(dict(seg))
    # Cap expression depth safely if a clip has extreme rapid-cut editing.
    while len(merged) > max_segments:
        # Merge the two shortest adjacent segments with closest centers.
        best_idx = min(
            range(len(merged) - 1),
            key=lambda i: abs(float(merged[i]["center_x"]) - float(merged[i + 1]["center_x"])),
        )
        left, right = merged[best_idx], merged[best_idx + 1]
        left_dur = max(0.01, float(left["end"]) - float(left["start"]))
        right_dur = max(0.01, float(right["end"]) - float(right["start"]))
        weighted = (float(left["center_x"]) * left_dur + float(right["center_x"]) * right_dur) / (left_dur + right_dur)
        merged[best_idx] = {
            "start": left["start"],
            "end": right["end"],
            "center_x": round(weighted, 4),
        }
        del merged[best_idx + 1]
    return merged


def detect_dynamic_crop_segments(
    source_path: Path,
    start: float,
    duration: float,
) -> list[dict]:
    """Build per-shot 9:16 crop center segments across detected scene boundaries."""
    cuts = detect_scene_cuts(source_path, start, duration)
    audio = local_audio(source_path, start, duration)
    # Refresh the face position in longer takes. Keep scene changes instantaneous.
    from math import ceil
    boundaries = [0.0] + cuts + [round(duration, 3)]
    bounds = [0.0]
    for left, right in zip(boundaries, boundaries[1:]):
        windows = min(12, max(1, ceil((right-left) / 3)))
        bounds.extend(left + (right-left)*i/windows for i in range(1, windows+1))
    raw_segments: list[dict] = []
    last_known_center: float | None = None

    for idx in range(len(bounds) - 1):
        seg_start = bounds[idx]
        seg_end = bounds[idx + 1]
        seg_dur = seg_end - seg_start
        if seg_dur <= 0:
            continue
        samples = 3 if len(bounds) > 2 else 5
        center = detect_speaker_center_ratio(source_path, start + seg_start, seg_dur, samples=samples,
            audio=audio[round(seg_start*8000):round(seg_end*8000)])
        if center is not None:
            last_known_center = center
        raw_segments.append({
            "start": round(seg_start, 3),
            "end": round(seg_end, 3),
            "center_x": round(center, 4) if center is not None else None,
        })

    if last_known_center is None:
        return []

    # Backfill/forward-fill shots that briefly lost face lock with the nearest known speaker position.
    first_valid = next(s["center_x"] for s in raw_segments if s["center_x"] is not None)
    running = first_valid
    filled: list[dict] = []
    for seg in raw_segments:
        if seg["center_x"] is not None:
            running = seg["center_x"]
        filled.append({
            "start": seg["start"],
            "end": seg["end"],
            "center_x": running,
        })

    segments = merge_similar_crop_segments(filled)
    for segment in segments[1:]:
        if not any(abs(segment["start"] - cut) < .002 for cut in cuts):
            segment["pan"] = True
    return segments


def build_dynamic_crop_x_expression(segments: list[dict]) -> str:
    """Build an FFmpeg runtime crop X expression supporting static or multi-shot reframing."""
    if not segments:
        return "trunc((iw-ow)/2)"
    if len(segments) == 1:
        cx = float(segments[0]["center_x"])
        return f"max(0,min(iw-ow,trunc(iw*{cx:.4f}-ow/2)))"

    # Ease across adjacent tracking windows without interpolating across cuts.
    expressions = []
    for i, segment in enumerate(segments):
        center = float(segment["center_x"])
        if i and segment.get("pan"):
            previous = float(segments[i-1]["center_x"])
            span = max(.01, min(.65, segment["end"] - segment["start"]))
            expressions.append(f"({previous:.4f}+({center-previous:.4f})*min(1,(t-{segment['start']:.3f})/{span:.3f}))")
        else:
            expressions.append(f"{center:.4f}")
    expr = expressions[-1]
    for seg, center in reversed(list(zip(segments[:-1], expressions[:-1]))):
        expr = f"if(lt(t,{float(seg['end']):.3f}),{center},{expr})"
    return f"max(0,min(iw-ow,trunc(iw*({expr})-ow/2)))"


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
    crop_center: float | None = None,
) -> list[str]:
    """Build FFmpeg video filter args for pad, blur_fill, or scene-aware dynamic smart_crop."""
    mode = (framing_mode or "pad").strip().lower()
    if mode not in {"pad", "blur_fill", "smart_crop"}:
        raise ValueError(f"Unsupported framing mode: {framing_mode}")

    wm = _watermark_filter(watermark)
    ass = f"ass=filename='{escape_ass_filter_path(caption_path)}'"

    if mode == "pad":
        return ["-vf", vertical_filter(caption_path, watermark)]

    if mode == "smart_crop":
        crop_segments = ([{"center_x":crop_center}] if crop_center is not None else
                         detect_dynamic_crop_segments(source_path, start, duration))
        if crop_segments:
            x_expr = build_dynamic_crop_x_expression(crop_segments)
            crop_expr = (
                "crop=w='min(iw,trunc(ih*9/16/2)*2)':h='min(ih,trunc(iw*16/9/2)*2)':"
                f"x='{x_expr}':"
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
    profile_cfg = workspace_profile_settings(video_id)
    caption_result = create_caption_file(
        video_id=video_id,
        candidate_id=candidate_id,
        platform=platform,
        caption_style=profile_cfg.get("caption_style", "bold_yellow"),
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
