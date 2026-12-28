"""Editable ASS caption inspection and safe re-rendering with QC revalidation.

Each edit creates a new reviewable asset and preserves the original.
"""
from uuid import uuid4
import base64
import hashlib
import json
from tempfile import TemporaryDirectory
from functools import lru_cache
from pathlib import Path
import re
import subprocess

from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import EditLineage, Candidate, ClipAsset, ProcessingJob, PublishingHandoff, Video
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
    from app.services.profile_context import active_workspace_filter_id
    workspace = active_workspace_filter_id(db)
    row = db.execute(
        select(ClipAsset, Candidate, ProcessingJob, Video)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(ClipAsset.id == clip_id, Video.workspace_id == workspace if workspace else True)
    ).first()
    if not row:
        raise HTTPException(404, "Clip not found.")
    return row


def audio_hints(samples):
    import numpy as np
    if len(samples) < 160:
        return [], []
    bars = [float(np.abs(block).max()) for block in np.array_split(samples, 160)]
    peak = max(1, max(bars))
    # Consecutive 50 ms blocks below about -45 dBFS. Never cut automatically.
    blocks = samples[:len(samples)//400*400].reshape((-1, 400))
    quiet = np.sqrt(np.mean(blocks**2, axis=1)) < 180
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    gaps = [{"start": int(a)*5, "end": int(b)*5} for a,b in edges.reshape((-1,2)) if b-a >= 12]
    return [round(v/peak, 3) for v in bars], gaps


@lru_cache(maxsize=64)
def waveform(path, size, mtime):
    from app.services.clip_renderer import local_audio
    return audio_hints(local_audio(path, 0, 180))


def uncertain_words(video_id, candidate):
    path = STORAGE_DIR / "transcripts" / f"{video_id}.json"
    try:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(STORAGE_DIR.resolve()):
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("video_id") != video_id:
            return None
        hints = []
        measured = False
        for word in data["words"]:
            score = word.get("probability")
            if (not isinstance(score, (int, float)) or not 0 <= score <= 1 or
                    not candidate.start_seconds <= word["start"] < candidate.end_seconds):
                continue
            measured = True
            if score < .65:
                hints.append(dict(start=round(100*(word["start"]-candidate.start_seconds)),
                                  text=word["text"], probability=score))
        return hints if measured else None
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return None


def versions(db, clip):
    origin = db.get(EditLineage, clip.id)
    root = db.get(ClipAsset, origin.root_id) if origin else db.scalar(select(ClipAsset).where(
        ClipAsset.candidate_id==clip.candidate_id).order_by(ClipAsset.version).limit(1))
    rows = db.scalars(select(ClipAsset).outerjoin(EditLineage,EditLineage.clip_id==ClipAsset.id)
        .where((ClipAsset.candidate_id==root.candidate_id) | (EditLineage.root_id==root.id))
        .order_by(ClipAsset.version)).all()
    return root.id, rows


def get_clip_captions(db, clip_id: str, *, editor=False) -> dict:
    clip, candidate, _, video = _load_clip_context(db, clip_id)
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
    extra = {}
    if editor:
        _, history = versions(db,clip)
        movie = _safe_storage_file(clip.clip_path)
        stat = movie.stat() if movie.is_file() else None
        extra["waveform"], extra["quiet"] = waveform(movie,stat.st_size,stat.st_mtime_ns) if stat else ([], [])
        extra["uncertain_words"] = uncertain_words(video.id, candidate)
        extra["versions"] = [dict(clip_id=v.id,version=v.version,duration=v.duration_seconds,
            status=v.review_status,quality=v.quality_status) for v in history]
    return {
        **extra,
        "clip_id": clip.id,
        "version": clip.version,
        "editable": not has_handoff,
        "candidate_start": candidate.start_seconds,
        "candidate_end": candidate.end_seconds,
        "events": events,
    }


def _rewrite_dialogue_text(original_raw: str, new_plain: str) -> str:
    """Retain generated word colors when a correction keeps the same word count."""
    safe = new_plain.replace("\\", "/")
    words = safe.split()
    tokens = re.split(r"(\{[^}]*\}|\\[Nn]|\s+)", original_raw)
    slots = [i for i in range(0, len(tokens), 2) if tokens[i]]
    if len(words) == len(slots):
        for i, word in zip(slots, words):
            tokens[i] = word
        return "".join(tokens)
    # Different token counts have no reliable per-word alignment.
    return safe


def ass_time(cs):
    return f"{cs//360000}:{(cs//6000)%60:02}:{(cs//100)%60:02}.{cs%100:02}"


def cue_cs(value):
    h,m,s = value.split(":")
    return round(100*(int(h)*3600+int(m)*60+float(s)))


def result_for(clip, parent, settings):
    report = clip.quality_report or {}
    return dict(clip_id=clip.id,original_clip_id=parent,version=clip.version,
                file_size_bytes=clip.file_size_bytes,quality_status=clip.quality_status,
                passed_checks=report.get("summary",{}).get("passed_checks"),
                total_checks=report.get("summary",{}).get("total_checks"), **settings)


def update_captions_and_rerender(
    db,
    clip_id: str,
    *,
    edits: list[dict],
    expected_version: int | None = None,
    trim_start_cs: int = 0,
    trim_end_cs: int | None = None,
    crop_center: float | None = None,
    preview_cs: int | None = None,
    framing_mode: str = "pad",
    normalize_audio: bool = False,
    upload_dir: Path | None = None,
) -> dict:
    if framing_mode not in VALID_FRAMING_MODES:
        raise HTTPException(422, f"Unsupported framing_mode: {framing_mode}")
    clip, candidate, job, video = _load_clip_context(db, clip_id)

    if expected_version is not None and expected_version != clip.version:
        raise HTTPException(409, "Reload the selected version before editing.")
    before = clip.updated_at, clip.caption_path, clip.clip_path, video.stored_filename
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
    source_path = u_dir / video.stored_filename
    if (not source_path.is_file() or source_path.is_symlink()
            or source_path.resolve().parent != u_dir.resolve()):
        raise HTTPException(404, "Original source video is unavailable for re-rendering.")

    length = round(100 * (candidate.end_seconds-candidate.start_seconds))
    stop_cs = trim_end_cs if trim_end_cs is not None else length
    trimmed = trim_start_cs != 0 or stop_cs != length
    if trim_start_cs < 0 or stop_cs > length or stop_cs-trim_start_cs < min(100,length):
        raise HTTPException(422, "Keep at least one second within the original clip.")
    if crop_center is not None and (framing_mode!="smart_crop" or not 0<=crop_center<=1):
        raise HTTPException(422, "Choose a valid horizontal crop position.")
    edit_map = {item["index"]: item for item in edits}
    if len(edit_map) != len(edits):
        raise HTTPException(422, "Edit each caption only once.")
    lines = ass_path.read_text(encoding="utf-8").splitlines()
    new_lines = []
    dialogue_idx = 0
    applied = 0
    for line in lines:
        m = DIALOGUE_RE.match(line)
        if not m:
            new_lines.append(line)
            continue
        fields = list(m.groups())
        if dialogue_idx in edit_map:
            item = edit_map[dialogue_idx]
            start_cs, end_cs = item.get("start_cs"), item.get("end_cs")
            if start_cs is not None or end_cs is not None:
                if (start_cs is None or end_cs is None or start_cs < 0 or start_cs >= end_cs
                        or end_cs > round(100 * (candidate.end_seconds - candidate.start_seconds))):
                    raise HTTPException(422, "Caption time must fit inside the clip.")
                fields[1:3] = [ass_time(start_cs), ass_time(end_cs)]
            if item["text"] != _strip_ass_tags(m.group(10)):
                fields[-1] = _rewrite_dialogue_text(m.group(10), _sanitize_plain_text(item["text"]))
            applied += 1
        dialogue_idx += 1
        if trimmed:
            left = max(trim_start_cs,cue_cs(fields[1]))
            right = min(stop_cs,cue_cs(fields[2]))
            if right <= left:
                continue
            fields[1:3] = [ass_time(left-trim_start_cs),ass_time(right-trim_start_cs)]
        new_lines.append(fields[0]+",".join(fields[1:]))

    if edit_map and applied != len(edit_map):
        raise HTTPException(422, "One or more caption event indices were out of range.")

    if trimmed and not any(DIALOGUE_RE.match(line) for line in new_lines):
        raise HTTPException(422, "Keep at least one caption in the trim.")
    start = float(candidate.start_seconds) + trim_start_cs/100
    duration = (stop_cs-trim_start_cs)/100 if trimmed else float(candidate.end_seconds)-start
    watermark = workspace_watermark(video.id,db=db)
    script = "\n".join(new_lines)+"\n"
    settings = dict(framing_mode=framing_mode,crop_center=crop_center,normalize_audio=normalize_audio,
                    trim_start_cs=trim_start_cs,trim_end_cs=stop_cs,edited_events=applied)
    def stamp(path):
        info=path.stat()
        return info.st_size, info.st_mtime_ns, info.st_ino
    source_stamp = stamp(source_path), stamp(ass_path)
    data = [clip_id, clip.version, str(clip.updated_at), source_stamp, settings, watermark, script]
    key = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    def previous():
        old = db.scalar(select(EditLineage).where(EditLineage.request_key==key))
        return result_for(db.get(ClipAsset,old.clip_id),clip_id,old.settings) if old else None
    if preview_cs is None and (cached:=previous()):
        return cached
    out_dir = _safe_storage_file(clip.clip_path).parent
    db.rollback()
    def filters(ass):
        return build_render_filter_args(source_path=source_path,start=start,duration=duration,
            caption_path=ass,watermark=watermark,framing_mode=framing_mode,crop_center=crop_center)
    if preview_cs is not None:
        offset = max(0,min(preview_cs/100-trim_start_cs/100,duration-.08))
        with TemporaryDirectory() as directory:
            draft = Path(directory)/"draft.ass"
            draft.write_text(script,encoding="utf-8")
            args = filters(draft)
            # Rebase the single decoded frame to its time on the draft's ASS track.
            clock = f"setpts=PTS+{offset:.3f}/TB,"
            if args[0]=="-vf":
                args[1]=clock+args[1]
            else:
                args[1]=args[1].replace("[0:v]split", "[0:v]"+clock+"split",1)
                args=args[:4]
            result=subprocess.run([get_ffmpeg_binary(),"-v","error","-nostdin","-ss",str(start+offset),
                "-i",str(source_path),*args,"-frames:v","1","-an","-c:v","mjpeg","-f","image2pipe","pipe:1"],
                capture_output=True,timeout=45)
            if result.returncode or not result.stdout:
                raise HTTPException(422,"Preview unavailable. Try another position.")
            return {"image":base64.b64encode(result.stdout).decode(), "offset":round(offset,2)}
    token = uuid4().hex
    out_dir.mkdir(parents=True, exist_ok=True)
    new_ass_path = out_dir / f"{token}.ass"
    new_mp4_path = out_dir / f"{token}.mp4"
    tmp_mp4_path = out_dir / f"{token}_tmp.mp4"
    try:
        new_ass_path.write_text(script, encoding="utf-8")
        filter_args = filters(new_ass_path)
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

        proc = subprocess.run(command, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not tmp_mp4_path.is_file() or tmp_mp4_path.stat().st_size == 0:
            raise HTTPException(422, "Rendering failed. Check the source and selected framing.")

        tmp_mp4_path.replace(new_mp4_path)
        qc = run_quality_control(new_mp4_path, caption_path=new_ass_path)

        # Preserve the source decision, score, and media. New media needs its own review.
        db.execute(text("BEGIN IMMEDIATE"))
        original, candidate, job, video = _load_clip_context(db, clip_id)
        if ((stamp(source_path),stamp(ass_path)) != source_stamp or before != (original.updated_at, original.caption_path, original.clip_path, video.stored_filename)
                or db.scalar(select(PublishingHandoff.id).where(
                    PublishingHandoff.clip_asset_id == clip_id, PublishingHandoff.withdrawn_at.is_(None)))):
            raise HTTPException(409, "The source changed during rendering. Reload before editing.")
        if cached:=previous():
            new_mp4_path.unlink(missing_ok=True)
            new_ass_path.unlink(missing_ok=True)
            return cached
        root_id, history = versions(db,original)
        version = max(v.version for v in history)+1
        if trimmed:
            # An independent candidate keeps scoring intervals aligned with the shorter media.
            candidate=Candidate(processing_job_id=job.id,attempt_number=candidate.attempt_number,
                source_candidate_id="edit_"+token,start_seconds=start,end_seconds=start+duration,
                title=original.title,engagement_score=candidate.engagement_score,
                reason="Manual trim. Original moment estimate inherited. Reassess the rendered version.")
            db.add(candidate)
            db.flush()
        clip = ClipAsset(candidate_id=candidate.id, version=version, title=original.title,
                         description=original.description, hashtags=original.hashtags,
                         clip_path=str(new_mp4_path.relative_to(BACKEND_DIR.resolve())),
                         caption_path=str(new_ass_path.relative_to(BACKEND_DIR.resolve())),
                         duration_seconds=duration, file_size_bytes=new_mp4_path.stat().st_size,
                         review_status="not_ready" if qc["status"] == "failed" else "pending_review",
                         quality_status=qc["status"], quality_report=qc)
        db.add(clip)
        db.flush()

        db.add(EditLineage(clip_id=clip.id,parent_id=clip_id,root_id=root_id,request_key=key,settings=settings))
        db.flush()
        return result_for(clip,clip_id,settings)
    except Exception as exc:
        # Only the fresh UUID paths from this request are eligible for cleanup.
        for output in (tmp_mp4_path, new_mp4_path, new_ass_path):
            output.unlink(missing_ok=True)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise HTTPException(504, "Render timed out. Try a shorter trim.") from None
        raise
