"""Read-only media identity. Keep every attempt and decision, group only proven copies."""
from collections import defaultdict
from functools import lru_cache
import hashlib

from sqlalchemy import select

from app.models import (Candidate, ClipAsset, ProcessingJob, PublishingHandoff,
                        ReviewDecision, SourceEntry, Video)
from app.services.autopilot_media_validation import AutopilotMediaValidationError, validate_autopilot_media
from app.services.clip_library_service import clip_query


def overlap(a, b):
    """Fraction of the longer interval covered by both cuts."""
    span = max(a[1] - a[0], b[1] - b[0])
    return max(0, min(a[1], b[1]) - max(a[0], b[0])) / span if span > 0 else 0


def source_keys(db, workspace):
    grouped = defaultdict(set)
    for video, identity in db.execute(select(SourceEntry.video_id, SourceEntry.identity).where(
            SourceEntry.workspace_id == workspace, SourceEntry.method == "upload",
            SourceEntry.identity.like("sha256:%"))):
        grouped[video].add(identity)
    return {video: next(iter(keys)) for video, keys in grouped.items() if len(keys) == 1}


def previous_cuts(video_id):
    from app.services.processing_job_service import SessionLocal
    with SessionLocal() as db:
        workspace = db.scalar(select(Video.workspace_id).where(Video.id == video_id))
        keys = source_keys(db, workspace)
        ids = {video_id}
        if video_id in keys:
            ids.update(k for k, v in keys.items() if v == keys[video_id])
        query = clip_query().where(Video.id.in_(ids), Video.workspace_id == workspace,
                                   ProcessingJob.status == "completed",
                                   ClipAsset.quality_status.in_(["passed", "passed_with_warnings"]))
        return [(candidate.start_seconds, candidate.end_seconds)
                for clip, candidate, job, _ in db.execute(query) if media_path(clip, candidate, job)]


def choose_distinct(candidates, limit, previous):
    intervals = list(previous)
    selected, skipped = [], []
    for item in candidates:
        cut = (float(item["start"]), float(item["end"]))
        if any(overlap(cut, prior) >= .9 for prior in intervals):
            skipped.append(item["candidate_id"])
            continue
        selected.append(item)
        intervals.append(cut)
        if len(selected) == limit:
            break
    return selected, skipped


def media_path(clip, candidate, job):
    try:
        return validate_autopilot_media(clip=clip, candidate=candidate, job=job)
    except AutopilotMediaValidationError:
        return None


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=4096)
def digest(path, version):
    with path.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").digest()
    if stamp(path) != version:
        raise OSError("Media changed while reading")
    return value


class Catalogue:
    """Index validated media by length then bytes. Never serialize another profile's rows."""
    def __init__(self, db, workspace, size=None, *, portfolio=False):
        self.workspace = workspace
        self.dismissals = {}
        self.db = db
        self.local = {}
        self.keys = {}
        self.copies = defaultdict(list)
        self.shared = set()
        self.missing = set()
        self.handed = set(db.scalars(select(PublishingHandoff.clip_asset_id).where(
            PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace)))
        query = clip_query().where(ProcessingJob.status == "completed",
                                   ClipAsset.quality_status.in_(["passed", "passed_with_warnings"]))
        if size is not None:
            query = query.where(ClipAsset.file_size_bytes == size)
        from sqlalchemy.orm import defer
        query = query.options(defer(ClipAsset.quality_report))
        buckets = defaultdict(list)
        for row in db.execute(query.where(Video.workspace_id == workspace)):
            clip, candidate, job, _ = row
            self.local[clip.id] = row
            buckets[clip.file_size_bytes].append(row)
        if portfolio and buckets:
            for row in db.execute(query.where(Video.workspace_id != workspace,
                                              ClipAsset.file_size_bytes.in_(list(buckets)))):
                buckets[row[0].file_size_bytes].append(row)
        for rows in buckets.values():
            if len(rows) == 1 and size is not None:
                continue
            for clip, candidate, job, video in rows:
                path = media_path(clip, candidate, job)
                try:
                    if path is None:
                        self.missing.add(clip.id)
                        continue
                    key = digest(path, stamp(path)) if len(rows) > 1 else clip.id
                except OSError:
                    self.missing.add(clip.id)
                    continue
                if video.workspace_id != workspace:
                    self.shared.add(key)
                    continue
                self.keys[clip.id] = key
                self.copies[key].append(clip)

    def key(self, clip_id):
        return self.keys.get(clip_id, clip_id)

    def siblings(self, clip_id):
        return [c for c in self.copies.get(self.key(clip_id), ()) if c.id != clip_id]

    def rejections(self, clip_id):
        for clip in self.siblings(clip_id):
            if clip.review_status != "rejected":
                continue
            if clip.id not in self.dismissals:
                last = self.db.scalar(select(ReviewDecision).where(ReviewDecision.clip_asset_id == clip.id)
                    .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc()).limit(1))
                self.dismissals[clip.id] = (last.reviewer_identifier if last and last.decision == "rejected"
                                              and last.reviewer_type == "human" else None)
            if self.dismissals[clip.id] != "owner:duplicate:" + clip_id:
                yield clip

    def conflict(self, clip_id):
        peers = self.siblings(clip_id)
        occupied = any(c.review_status == "approved" or c.id in self.handed for c in peers)
        rejected = any(self.rejections(clip_id))
        shared = self.key(clip_id) in self.shared
        return occupied, rejected, shared

    def reuse_identifier(self, clip_id):
        key = self.key(clip_id)
        return "owner:reuse:" + key.hex() if isinstance(key, bytes) else None

    def summary(self):
        pending = {self.key(i) for i, row in self.local.items() if row[0].review_status == "pending_review"}
        return dict(unique_media=len(self.copies), duplicate_records=len(self.keys) - len(self.copies),
                    unverified_media=len(self.missing.intersection(self.local)), review_groups=len(pending))


def duplicate_gate(db, clip, workspace, *, automated=False, approving=False, reason=None, confirmed=False, index=None):
    index = index or Catalogue(db, workspace, clip.file_size_bytes, portfolio=True)
    occupied, rejected, shared = index.conflict(clip.id)
    if occupied:
        return "identical_clip_already_approved_or_queued"
    if automated and (index.siblings(clip.id) or shared):
        return "duplicate_requires_human_review"
    if not (shared or rejected):
        return None
    if approving:
        if not (confirmed and reason and reason.strip()):
            return "confirm_intentional_reuse_with_reason"
    else:
        decision = db.scalar(select(ReviewDecision).where(ReviewDecision.clip_asset_id == clip.id)
                             .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc()).limit(1))
        if (not decision or decision.decision != "approved" or decision.reviewer_type != "human"
                or decision.reviewer_identifier != index.reuse_identifier(clip.id) or not decision.reason
                or any(c.updated_at >= decision.created_at for c in index.rejections(clip.id))):
            return "reopen_and_confirm_intentional_reuse"
    return None


def review_details(db, row, index=None):
    from app.services.clip_library_service import serialize_clip
    from app.services.content_rights_verification_service import verify_content_rights
    from app.models import ClipScore, ClipAutopilot

    workspace = row[3].workspace_id
    identifier = row[0].id
    index = index or Catalogue(db, workspace, row[0].file_size_bytes, portfolio=True)
    clip, candidate, job, video = row
    payload = serialize_clip(*row)
    rights = verify_content_rights(db, workspace_id=workspace, video_id=video.id)
    occupied, rejected, shared = index.conflict(identifier)
    blockers = list(rights.blockers)
    if media_path(clip, candidate, job) is None or identifier in index.missing:
        blockers.append("media_unavailable")
    if db.scalar(select(ClipAutopilot.human_hold_active).where(ClipAutopilot.clip_asset_id == identifier)):
        blockers.append("human_hold")
    if not db.scalar(select(ClipScore.id).where(ClipScore.clip_asset_id == identifier,
                                               ClipScore.scoring_stage == "final").limit(1)):
        blockers.append("final_score_missing")
    if occupied:
        blockers.append("identical_clip_already_approved_or_queued")
    if clip.review_status == "approved" and identifier not in index.handed:
        from app.services.autopilot_handoff_service import require_latest_human_approval, AutopilotHandoffError
        try:
            require_latest_human_approval(db, identifier)
        except AutopilotHandoffError:
            blockers.append("human_approval_required")
        if not occupied:
            gate = duplicate_gate(db, clip, workspace, index=index)
            if gate:
                blockers.append(gate)
    payload.update(
        queued=identifier in index.handed, copies=[dict(clip_id=c.id, title=c.title, review_status=c.review_status)
                for c in index.siblings(identifier)],
        shared_media=shared, rejected_copy=rejected, duplicate_occupied=occupied,
        rights_confirmed=rights.confirmed, handoff_blockers=blockers,
    )
    return payload


def grouped_page(db, query, workspace, page, page_size, focus, schedule):
    index = Catalogue(db, workspace, portfolio=True)
    ids = db.scalars(query.with_only_columns(ClipAsset.id, maintain_column_froms=True))
    groups = {}
    for identifier in ids:
        if schedule and identifier in index.handed:
            continue
        key = identifier if schedule else index.key(identifier)
        if key not in groups or identifier == focus:
            groups[key] = identifier
    ordered = list(groups.values())
    if focus in ordered:
        page = ordered.index(focus) // page_size + 1
    pages = (len(ordered) + page_size - 1) // page_size
    page = min(page, max(pages, 1))
    clips = []
    for identifier in ordered[(page-1)*page_size:page*page_size]:
        row = index.local.get(identifier)
        if not row:
            row = db.execute(clip_query().where(ClipAsset.id == identifier,
                                                Video.workspace_id == workspace)).one()
        payload = review_details(db, row, index)
        clips.append(payload)
    return dict(page=page, page_size=page_size, total_pages=pages, total=len(groups),
                count=len(clips), clips=clips, **index.summary())


def compare_cuts(db, workspace, identifier):
    """Bound perceptual scans. Suggestions never establish permissions or merge decisions."""
    from fastapi import HTTPException
    from app.services.source_similarity import compare, sample
    from subprocess import SubprocessError
    index = Catalogue(db, workspace)
    if identifier not in index.local:
        raise HTTPException(404, "Clip unavailable")
    def fingerprint(row):
        path = media_path(*row[:3])
        if path:
            try:
                stat = path.stat()
                return sample(path, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            except (HTTPException, OSError, SubprocessError):
                pass
        return None

    row = index.local[identifier]
    clip, cut, _, video = row
    keys = source_keys(db, workspace)
    matches, candidates = [], []
    seen = {index.key(identifier)}
    for other, candidate, job, source in sorted(index.local.values(), key=lambda r: r[0].id):
        if index.key(other.id) in seen:
            continue
        seen.add(index.key(other.id))
        if keys.get(video.id, video.id) == keys.get(source.id, source.id):
            fraction = overlap((cut.start_seconds, cut.end_seconds), (candidate.start_seconds, candidate.end_seconds))
            if fraction >= .5:
                matches.append(dict(clip_id=other.id, title=other.title, kind="overlap", percent=round(100*fraction)))
                continue
        distance = abs(other.duration_seconds - clip.duration_seconds)
        if distance <= .031 * clip.duration_seconds:
            candidates.append((distance, other.id))
    checked = 0
    reference = fingerprint(row) if candidates else None
    if reference:
        for _, other_id in sorted(candidates)[:8]:
            match = compare(reference, fingerprint(index.local[other_id]))
            checked += int(match is not None)
            if match:
                matches.append(dict(clip_id=other_id, title=index.local[other_id][0].title, kind="visual"))
    return dict(matches=matches, visual_checked=checked, candidates=len(candidates))


@lru_cache(maxsize=96)
def poster(path, version):
    """Choose the sharpest well-lit frame without storing another media file."""
    import cv2
    video = cv2.VideoCapture(str(path))
    best, quality = None, -1
    try:
        length = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
        for fraction in (.12, .37, .64, .82):
            video.set(cv2.CAP_PROP_POS_FRAMES, int(length * fraction))
            ok, frame = video.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            frame = cv2.resize(frame, (320, max(1, round(320*h/w))), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            brightness = float(gray.mean())
            score = cv2.Laplacian(gray, cv2.CV_64F).var() * min(brightness, 255-brightness, 70)
            if score > quality:
                best, quality = frame, score
    finally:
        video.release()
    if best is None or stamp(path) != version:
        return None
    ok, image = cv2.imencode(".jpg", best, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return image.tobytes() if ok else None
