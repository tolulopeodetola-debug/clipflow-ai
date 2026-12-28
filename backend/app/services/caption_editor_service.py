"""Editable ASS caption inspection and safe re-rendering with QC revalidation.

Preserves immutable handoff provenance: clips with an existing PublishingHandoff
cannot be mutated in place.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess

from fastapi import HTTPException
from sqlalchemy import select

from app.models import Candidate, ClipAsset, ProcessingJob, PublishingHandoff, Video
from app.services.clip_renderer import (
    BACKEND_DIR,
    UPLOAD_DIR,
    build_render_filter_args,
    get_ffmpeg_binary,
    workspace_watermark,
)
from app.services.quality_control import run_quality_control

STORAGE_DIR = (BACKEND_DIR / "storage").resolve()
DIALOGUE_RE = re.compile(
    r"^(Dialogue:\s*\d+,)([^,]+),([^,]+),([^,]*),([^,]*),(\d+),(\d+),(\d+),([^,]*),(.*)$"
)
ASS_TAG_RE = re.compile(r"\{[^}]*\}")
VALID_FRAMING_MODES = frozenset({"pad", "blur_fill", "smart_crop"})


def _safe_storage_file(relative_or_abs: str) -> Path:
    raw = Path(relative_or_abs)
    candidate = raw if raw.is_absolute() else (BACKEND_DIR / raw)
    resolved = candidate.resolve()
    if not resolved.is_relative_to(STORAGE_DIR):
        raise HTTPException(409, "Media path is outside workspace storage.")
    return resolved


def _strip_ass_tags(text: str) -> str:
    cleaned = ASS_TAG_RE.sub("", text)
    cleaned = cleaned.replace("\\N", " ").replace("\\n", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _sanitize_plain_text(text: str) -> str:
    # Strip control chars and ASS override braces to prevent filter/ASS injection.
    clean = re.sub(r"[{}\r\n\t]", " ", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean or len(clean) > 300:
        raise HTTPException(422, "Caption line text must be 1 to 300 characters.")
    return clean


def _load_clip_context(db, clip_id: str):
    row = db.execute(
        select(ClipAsset, Candidate, ProcessingJob, Video)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(ClipAsset.id == clip_id)
    ).first()
    if not row:
        raise HTTPException(404, "Clip not found.")
    return row


def get_clip_captions(db, clip_id: str) -> dict:
    clip, candidate, _, _ = _load_clip_context(db, clip_id)
    if not clip.caption_path:
        raise HTTPException(404, "No caption file recorded for this clip.")
    ass_path = _safe_storage_file(clip.caption_path)
    if not ass_path.is_file():
        raise HTTPException(404, "Caption file is unavailable on disk.")

    events = []
    idx = 0
    for line in ass_path.read_text(encoding="utf-8").splitlines():
        m = DIALOGUE_RE.match(line)
        if not m:
            continue
        events.append({
            "index": idx,
            "start": m.group(2),
            "end": m.group(3),
            "text": _strip_ass_tags(m.group(10)),
        })
        idx += 1

    has_handoff = bool(
        db.scalar(select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.clip_asset_id == clip.id))
    )
    return {
        "clip_id": clip.id,
        "version": clip.version,
        "editable": not has_handoff,
        "candidate_start": candidate.start_seconds,
        "candidate_end": candidate.end_seconds,
        "events": events,
    }


def _rewrite_dialogue_text(original_raw: str, new_plain: str) -> str:
    """Preserve leading ASS alignment/positioning override tag if present, then insert clean text."""
    leading = ""
    if original_raw.startswith("{"):
        end_brace = original_raw.find("}")
        if end_brace != -1:
            leading = original_raw[: end_brace + 1]
    # Escape backslashes so ASS doesn't interpret user input as control sequences.
    safe = new_plain.replace("\\", "/")
    return f"{leading}{safe}"


def update_captions_and_rerender(
    db,
    clip_id: str,
    *,
    edits: list[dict],
    framing_mode: str = "pad",
    normalize_audio: bool = False,
    upload_dir: Path | None = None,
) -> dict:
    if framing_mode not in VALID_FRAMING_MODES:
        raise HTTPException(422, f"Unsupported framing_mode: {framing_mode}")
    clip, candidate, job, video = _load_clip_context(db, clip_id)

    has_handoff = db.scalar(
        select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.clip_asset_id == clip.id)
    )
    if has_handoff:
        raise HTTPException(
            409,
            "Clip already has a durable publishing handoff and cannot be re-rendered in place.",
        )

    if not clip.caption_path:
        raise HTTPException(404, "No caption file recorded for this clip.")
    ass_path = _safe_storage_file(clip.caption_path)
    if not ass_path.is_file():
        raise HTTPException(404, "Caption file is unavailable on disk.")

    u_dir = upload_dir or UPLOAD_DIR
    source_path = (u_dir / video.stored_filename).resolve()
    if not source_path.is_file() or source_path.is_symlink():
        raise HTTPException(404, "Original source video is unavailable for re-rendering.")

    edit_map = {int(item["index"]): _sanitize_plain_text(item["text"]) for item in edits}
    lines = ass_path.read_text(encoding="utf-8").splitlines()
    new_lines = []
    dialogue_idx = 0
    applied = 0
    for line in lines:
        m = DIALOGUE_RE.match(line)
        if not m:
            new_lines.append(line)
            continue
        if dialogue_idx in edit_map:
            rebuilt = _rewrite_dialogue_text(m.group(10), edit_map[dialogue_idx])
            prefix = m.group(1) + ",".join(m.group(i) for i in range(2, 10)) + ","
            new_lines.append(f"{prefix}{rebuilt}")
            applied += 1
        else:
            new_lines.append(line)
        dialogue_idx += 1

    if edit_map and applied != len(edit_map):
        raise HTTPException(422, "One or more caption event indices were out of range.")

    next_version = (clip.version or 1) + 1
    out_dir = _safe_storage_file(clip.clip_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    new_ass_path = out_dir / f"{candidate.source_candidate_id}_v{next_version}.ass"
    new_mp4_path = out_dir / f"{candidate.source_candidate_id}_v{next_version}.mp4"
    tmp_mp4_path = out_dir / f"{candidate.source_candidate_id}_v{next_version}_tmp.mp4"

    new_ass_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    start = float(candidate.start_seconds)
    duration = float(candidate.end_seconds) - start
    if duration <= 0:
        raise HTTPException(422, "Invalid candidate duration.")

    watermark = workspace_watermark(video.id)
    filter_args = build_render_filter_args(
        source_path=source_path,
        start=start,
        duration=duration,
        caption_path=new_ass_path,
        watermark=watermark,
        framing_mode=framing_mode,
    )
    command = [
        get_ffmpeg_binary(),
        "-y",
        "-ss", str(start),
        "-i", str(source_path),
        "-t", str(duration),
        *filter_args,
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
    ]
    if normalize_audio:
        command.extend(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"])
    command.extend([
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(tmp_mp4_path),
    ])

    tmp_mp4_path.unlink(missing_ok=True)
    proc = subprocess.run(command, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not tmp_mp4_path.is_file() or tmp_mp4_path.stat().st_size == 0:
        tmp_mp4_path.unlink(missing_ok=True)
        raise HTTPException(422, f"Re-render failed: {proc.stderr[-1500:]}")

    tmp_mp4_path.replace(new_mp4_path)
    qc = run_quality_control(new_mp4_path, caption_path=new_ass_path)

    clip.clip_path = str(new_mp4_path.relative_to(BACKEND_DIR.resolve()))
    clip.caption_path = str(new_ass_path.relative_to(BACKEND_DIR.resolve()))
    clip.file_size_bytes = new_mp4_path.stat().st_size
    clip.version = next_version
    clip.quality_status = qc["status"]
    clip.quality_report = qc
    clip.updated_at = datetime.now(timezone.utc)
    db.add(clip)
    db.flush()

    return {
        "clip_id": clip.id,
        "version": clip.version,
        "framing_mode": framing_mode,
        "normalize_audio": normalize_audio,
        "edited_events": applied,
        "file_size_bytes": clip.file_size_bytes,
        "quality_status": clip.quality_status,
        "passed_checks": qc["summary"]["passed_checks"],
        "total_checks": qc["summary"]["total_checks"],
    }
