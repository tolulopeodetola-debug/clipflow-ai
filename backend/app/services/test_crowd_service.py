"""Local vision panels with explicit legacy review modes and human overrides.

Simulates platform-native social communities (YT Shorts, IG Reels, TikTok, FB Reels,
X, Threads) voting independently to nominate winning clips and automatically sending
below-threshold clips to the 30-day Quarantine folder.
"""
from datetime import datetime, timezone
import json
import os
from statistics import mean

from sqlalchemy import func, select, text
import httpx
import subprocess
from app.services import local_inference, quarantine_service

from app.models import (
    Candidate,
    ClipAsset,
    ClipScore,
    PanelSession,
    PanelVote,
    ProcessingJob,
    QuarantinedClip,
    Video,
)
from app.services.quarantine_service import (
    QuarantineError,
    quarantine_clip,
    restore_quarantined_clip,
)
from app.services.test_crowd_personas import JudgePersona, PLATFORM_PERSONAS


class PanelError(ValueError):
    """Panel evaluation or voting constraint failure."""


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _load_clip_bundle(db, workspace: str, clip_id: str):
    row = db.execute(
        select(ClipAsset, Candidate, ProcessingJob, Video)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(ClipAsset.id == clip_id, Video.workspace_id == workspace)
    ).first()
    if not row:
        raise PanelError("Clip not found in workspace.")
    clip, candidate, job, video = row
    score = db.scalar(
        select(ClipScore)
        .where(ClipScore.clip_asset_id == clip.id, ClipScore.scoring_stage == "final")
        .order_by(ClipScore.created_at.desc())
        .limit(1)
    )
    return clip, candidate, job, video, score


def _heuristic_judge(
    persona: JudgePersona,
    clip: ClipAsset,
    candidate: Candidate,
    score: ClipScore | None,
) -> dict:
    """Deterministic local evaluation grounded in real clip signals (zero random numbers)."""
    duration = float(clip.duration_seconds or max(1.0, candidate.end_seconds - candidate.start_seconds))
    title = (clip.title or candidate.title or "").strip()
    hook = (candidate.hook or "").strip()
    summary = (candidate.summary or "").strip()

    # 1. Hook strength signal (0-100)
    base_hook = float(score.hook_score) if score and score.hook_score is not None else float(candidate.engagement_score or 68)
    if hook and len(hook) >= 15:
        base_hook = min(98.0, base_hook + 4.0)
    if not title or len(title) < 6:
        base_hook -= 10.0

    # 2. Pacing & platform duration-fit signal (0-100)
    if persona.ideal_min_sec <= duration <= persona.ideal_max_sec:
        pacing = 84.0
    elif duration < persona.ideal_min_sec:
        pacing = max(35.0, 80.0 - (persona.ideal_min_sec - duration) * 2.5)
    else:
        pacing = max(30.0, 82.0 - (duration - persona.ideal_max_sec) * 1.2)
    if score and score.retention_score is not None:
        pacing = (pacing + float(score.retention_score)) / 2.0

    # 3. Clarity & technical polish signal (0-100)
    if clip.quality_status == "passed":
        clarity = 86.0
    elif clip.quality_status == "passed_with_warnings":
        clarity = 74.0
    else:
        clarity = 32.0
    if clip.caption_path:
        clarity = min(96.0, clarity + 4.0)
    if summary and len(summary) >= 20:
        clarity = min(96.0, clarity + 3.0)

    raw = (
        base_hook * persona.hook_weight
        + pacing * persona.pacing_weight
        + clarity * persona.clarity_weight
        - persona.strictness
    )
    final_score = round(max(0.0, min(100.0, raw)), 1)
    vote = "nominate" if final_score >= 65.0 else "pass"

    if duration < persona.ideal_min_sec:
        dur_note = f"Clip is short ({duration:.0f}s vs ideal {persona.ideal_min_sec:.0f}–{persona.ideal_max_sec:.0f}s)."
    elif duration > persona.ideal_max_sec:
        dur_note = f"Clip runs long ({duration:.0f}s vs ideal {persona.ideal_min_sec:.0f}–{persona.ideal_max_sec:.0f}s)."
    else:
        dur_note = f"Runtime ({duration:.0f}s) hits the {persona.platform} sweet spot."

    qc_note = (
        "Clean technical QC."
        if clip.quality_status == "passed"
        else "QC passed with warnings."
        if clip.quality_status == "passed_with_warnings"
        else "Technical QC failed — blocks posting."
    )
    hook_reaction = (
        f"Strong opening pull ({hook[:90]})."
        if vote == "nominate" and hook
        else f"Title '{title[:60]}' holds attention."
        if vote == "nominate"
        else f"Opening feels soft for {persona.platform}; needs sharper first 2 seconds."
    )
    critique = f"{dur_note} {qc_note} Evaluated on {persona.focus.replace('_', ' ')} (heuristic local panel)."
    return {
        "persona_id": persona.persona_id,
        "persona_name": persona.name,
        "persona_role": persona.role,
        "vote": vote,
        "score": final_score,
        "hook_reaction": hook_reaction[:200],
        "critique": critique[:500],
    }


def _openai_judge_panel(
    personas: tuple[JudgePersona, ...],
    platform: str,
    clip: ClipAsset,
    candidate: Candidate,
    score: ClipScore | None,
) -> list[dict]:
    """Run live multi-persona OpenAI evaluation when OPENAI_API_KEY is configured."""
    from openai import OpenAI

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise PanelError("OPENAI_API_KEY is not configured.")

    model = os.getenv("OPENAI_SCORING_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4.1-mini"
    client = OpenAI(api_key=api_key)
    prompt = {
        "platform": platform,
        "clip": {
            "title": clip.title,
            "description": clip.description or "",
            "duration_seconds": clip.duration_seconds,
            "quality_status": clip.quality_status,
            "hook": candidate.hook or "",
            "summary": candidate.summary or "",
            "reason": candidate.reason or "",
            "overall_ai_score": score.overall_score if score else None,
        },
        "panelists": [
            {"persona_id": p.persona_id, "name": p.name, "role": p.role, "focus": p.focus}
            for p in personas
        ],
        "instructions": (
            "Return strict JSON: {\"votes\": [{\"persona_id\": str, \"vote\": \"nominate\"|\"pass\", "
            "\"score\": number 0..100, \"hook_reaction\": str, \"critique\": str}]}. "
            "Judge honestly as real viewers of this platform; do not inflate weak clips."
        ),
    }
    resp = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "You simulate a candid social-media viewer test crowd. Return JSON only."},
            {"role": "user", "content": json.dumps(prompt)},
        ],
        temperature=0.3,
    )
    payload = json.loads(resp.choices[0].message.content or "{}")
    raw_votes = {v.get("persona_id"): v for v in payload.get("votes", []) if isinstance(v, dict)}
    results = []
    for p in personas:
        item = raw_votes.get(p.persona_id)
        if not item:
            raise PanelError(f"AI panel response missing vote for {p.persona_id}.")
        sc = float(item.get("score", 0))
        if not (0.0 <= sc <= 100.0):
            raise PanelError("AI panel returned out-of-range score.")
        vote = str(item.get("vote", "pass")).lower()
        if vote not in {"nominate", "pass"}:
            vote = "nominate" if sc >= 65.0 else "pass"
        results.append({
            "persona_id": p.persona_id,
            "persona_name": p.name,
            "persona_role": p.role,
            "vote": vote,
            "score": round(sc, 1),
            "hook_reaction": str(item.get("hook_reaction") or "Reviewed clip opening.")[:200],
            "critique": str(item.get("critique") or "No detailed critique supplied.")[:500],
        })
    return results


def _recompute_session(session: PanelSession, votes: list[PanelVote]) -> None:
    yes = sum(1 for v in votes if v.vote == "nominate")
    no = sum(1 for v in votes if v.vote == "pass")
    total = max(1, len(votes))
    approval_pct = round((yes / total) * 100.0, 1)
    avg_score = round(mean(v.score for v in votes), 1) if votes else 0.0
    session.panel_size = len(votes)
    session.yes_votes = yes
    session.no_votes = no
    session.approval_pct = approval_pct
    session.average_score = avg_score
    passed = approval_pct >= session.nomination_threshold and avg_score >= session.min_avg_score
    session.verdict = "nominated" if passed else "quarantined"
    session.summary = (
        f"{session.platform} test crowd: {yes}/{len(votes)} voted to nominate "
        f"({approval_pct}% approval, avg {avg_score}/100) — "
        + ("Panel threshold met. Delivery checks still apply." if passed else "BELOW THRESHOLD (quarantine candidate).")
    )


def _vision_winner(session, votes):
    judges = [v for v in votes if v.judge_type == "ai_persona"]
    return bool(
        session.vision_model and session.media_sha256
        and session.human_override_verdict != "quarantined"
        and session.verdict == "nominated"
        and len(judges) == 5
        and {v.persona_id for v in judges} == {p.persona_id for p in PLATFORM_PERSONAS[session.platform]}
        and sum(v.vote == "nominate" for v in judges) * 20 >= max(60, session.nomination_threshold)
        and mean(v.score for v in judges) >= session.min_avg_score
    )


def serialize_session(
    db,
    session: PanelSession,
    *,
    clip_title: str | None = None,
    quarantine_record: dict | None = None,
) -> dict:
    votes = db.scalars(
        select(PanelVote)
        .where(PanelVote.session_id == session.id)
        .order_by(PanelVote.created_at.asc(), PanelVote.id.asc())
    ).all()
    effective = session.human_override_verdict or session.verdict
    return {
        "id": session.id,
        "clip_asset_id": session.clip_asset_id,
        "clip_title": clip_title,
        "platform": session.platform,
        "judge_mode": "ollama_vision" if session.vision_model else session.judge_mode,
        "vision_model": session.vision_model,
        "panel_size": session.panel_size,
        "nomination_threshold": session.nomination_threshold,
        "min_avg_score": session.min_avg_score,
        "yes_votes": session.yes_votes,
        "no_votes": session.no_votes,
        "approval_pct": session.approval_pct,
        "average_score": session.average_score,
        "verdict": session.verdict,
        "effective_verdict": effective,
        "vision_winner": _vision_winner(session, votes),
        "human_override_verdict": session.human_override_verdict,
        "human_override_reason": session.human_override_reason,
        "human_override_at": _utc(session.human_override_at),
        "summary": session.summary,
        "created_at": _utc(session.created_at),
        "quarantine": quarantine_record,
        "votes": [
            {
                "id": v.id,
                "judge_type": v.judge_type,
                "persona_id": v.persona_id,
                "persona_name": v.persona_name,
                "persona_role": v.persona_role,
                "vote": v.vote,
                "score": v.score,
                "hook_reaction": v.hook_reaction,
                "critique": v.critique,
                "created_at": _utc(v.created_at),
            }
            for v in votes
        ],
    }


def evaluate_clip_panel(
    db,
    workspace: str,
    clip_id: str,
    *,
    platform: str,
    nomination_threshold: float = 60.0,
    min_avg_score: float = 65.0,
    auto_quarantine: bool = True,
    use_ai: bool | None = None,
    engine: str | None = None,
    now: datetime | None = None,
    storage_dir=None,
    backend_dir=None,
) -> dict:
    """Run a 5-judge platform test-crowd panel and auto-quarantine below-threshold clips."""
    if platform not in PLATFORM_PERSONAS:
        raise PanelError(f"Unsupported test-crowd platform: {platform}")
    now = now or datetime.now(timezone.utc)
    clip, candidate, _job, _video, score = _load_clip_bundle(db, workspace, clip_id)
    personas = PLATFORM_PERSONAS[platform]

    engine = engine or ("heuristic" if use_ai is False else "ollama")
    fingerprint = None
    if engine == "ollama":
        if _job.status != "completed" or clip.quality_status not in {"passed","passed_with_warnings"}:
            raise PanelError("Only completed, reviewable clips can be judged.")
        try:
            root = (backend_dir or quarantine_service.BACKEND_DIR).resolve()
            path = quarantine_service._safe_resolve(clip.clip_path,root/"storage",root)
            if not path.is_file() or path.stat().st_size != clip.file_size_bytes:
                raise PanelError("The rendered file is missing or changed.")
            fingerprint = local_inference.digest(path)
            snapshot = (clip.clip_path,clip.title,clip.updated_at,clip.review_status)
            previous = latest_session(db,workspace,clip_id,platform)
            previous_id = previous.id if previous else None
            # Release SQLite before the five independent inferences.
            from types import SimpleNamespace
            info = SimpleNamespace(title=clip.title,duration_seconds=clip.duration_seconds)
            interval = SimpleNamespace(start_seconds=candidate.start_seconds,end_seconds=candidate.end_seconds)
            video_id = _video.id
            db.rollback()
            raw_votes = local_inference.panel(path, info, interval, video_id, personas)
            db.execute(text("BEGIN IMMEDIATE"))
            clip, candidate, _job, _video, score = _load_clip_bundle(db,workspace,clip_id)
            latest = latest_session(db,workspace,clip_id,platform)
            if (snapshot != (clip.clip_path,clip.title,clip.updated_at,clip.review_status)
                    or fingerprint != local_inference.digest(path)
                    or previous_id != (latest.id if latest else None)):
                raise PanelError("Clip or panel changed. Refresh before judging again.")
        except PanelError:
            raise
        except (ValueError, KeyError, AttributeError, TypeError, OSError, subprocess.SubprocessError, httpx.HTTPError):
            raise PanelError("Local review incomplete. Check Ollama, qwen3.5:4b and the clip. No vote saved.") from None
        judge_mode = "hybrid"
    elif engine == "openai" and use_ai is True and not local_inference.local_enabled():
        raw_votes = _openai_judge_panel(personas, platform, clip, candidate, score)
        judge_mode = "openai_ai"
    elif engine == "heuristic":
        raw_votes = [_heuristic_judge(p, clip, candidate, score) for p in personas]
        judge_mode = "heuristic_local"
    else:
        raise PanelError("Explicit provider selection required.")

    session = PanelSession(
        workspace_id=workspace,
        clip_asset_id=clip.id,
        platform=platform,
        judge_mode=judge_mode,
        vision_model=local_inference.VISION if fingerprint else None,
        media_sha256=fingerprint,
        panel_size=len(raw_votes),
        nomination_threshold=float(nomination_threshold),
        min_avg_score=float(min_avg_score),
        verdict="quarantined",
        summary="Pending tally",
        created_at=now,
    )
    db.add(session)
    db.flush()

    vote_rows = []
    for rv in raw_votes:
        v = PanelVote(
            session_id=session.id,
            judge_type="ai_persona",
            persona_id=rv["persona_id"],
            persona_name=rv["persona_name"],
            persona_role=rv["persona_role"],
            vote=rv["vote"],
            score=rv["score"],
            hook_reaction=rv["hook_reaction"],
            critique=rv["critique"],
            created_at=now,
        )
        db.add(v)
        vote_rows.append(v)
    db.flush()
    _recompute_session(session, vote_rows)
    db.add(session)
    db.flush()

    q_info = None
    if session.verdict == "nominated" and fingerprint:
        active = db.scalar(select(QuarantinedClip).where(QuarantinedClip.clip_asset_id==clip.id,
            QuarantinedClip.workspace_id==workspace, QuarantinedClip.status=="quarantined"))
        if active and active.panel_session_id and active.sha256 == fingerprint:
            prior = db.get(PanelSession,active.panel_session_id)
            if prior and not prior.human_override_verdict:
                q_info = restore_quarantined_clip(db,workspace,clip.id,now=now)
    if session.verdict == "quarantined" and auto_quarantine:
        try:
            q_info = quarantine_clip(
                db,
                workspace,
                clip.id,
                reason=f"{platform} test crowd below threshold ({session.approval_pct}% / avg {session.average_score})",
                panel_session_id=session.id,
                now=now,
                storage_dir=storage_dir,
                backend_dir=backend_dir,
            )
        except QuarantineError as exc:
            q_info = {"skipped": True, "reason": str(exc)}

    return serialize_session(db, session, clip_title=clip.title, quarantine_record=q_info)


def cast_human_panel_decision(
    db,
    workspace: str,
    session_id: str,
    *,
    vote: str | None = None,
    score: float | None = None,
    critique: str | None = None,
    override_verdict: str | None = None,
    override_reason: str | None = None,
    now: datetime | None = None,
    storage_dir=None,
    backend_dir=None,
) -> dict:
    """Record a human judge vote and/or explicit human nomination/quarantine override."""
    now = now or datetime.now(timezone.utc)
    session = db.scalar(
        select(PanelSession).where(
            PanelSession.id == str(session_id),
            PanelSession.workspace_id == workspace,
        )
    )
    if not session:
        raise PanelError("Panel session not found.")
    clip = db.get(ClipAsset, session.clip_asset_id)

    if latest_session(db,workspace,clip.id,session.platform).id != session.id:
        raise PanelError("Only the latest panel for this platform can be changed.")
    if vote is not None:
        if db.scalar(select(PanelVote.id).where(PanelVote.session_id==session.id, PanelVote.judge_type=="human")):
            raise PanelError("An owner ballot has already been counted.")
        if vote not in {"nominate", "pass"}:
            raise PanelError("Vote must be 'nominate' or 'pass'.")
        sc = float(score if score is not None else (85.0 if vote == "nominate" else 40.0))
        if not (0.0 <= sc <= 100.0):
            raise PanelError("Score must be between 0 and 100.")
        db.add(
            PanelVote(
                session_id=session.id,
                judge_type="human",
                persona_id="human_owner",
                persona_name="Owner (Human Judge)",
                persona_role="Channel Owner & Final Panelist",
                vote=vote,
                score=round(sc, 1),
                hook_reaction="Owner review vote",
                critique=(critique or "Manual panelist decision by channel owner.")[:500],
                created_at=now,
            )
        )
        session.judge_mode = "hybrid"
        db.flush()
        all_votes = db.scalars(select(PanelVote).where(PanelVote.session_id == session.id)).all()
        _recompute_session(session, all_votes)

    q_info = None
    if override_verdict is not None:
        if override_verdict not in {"nominated", "quarantined"}:
            raise PanelError("Override verdict must be 'nominated' or 'quarantined'.")
        session.human_override_verdict = override_verdict
        session.human_override_reason = (override_reason or "Explicit owner panel override")[:500]
        session.human_override_at = now
        session.judge_mode = "hybrid"

        db.flush()
        is_currently_quarantined = bool(
            db.scalar(
                select(QuarantinedClip.id).where(
                    QuarantinedClip.clip_asset_id == session.clip_asset_id,
                    QuarantinedClip.status == "quarantined",
                )
            )
        )
        if override_verdict == "nominated" and is_currently_quarantined:
            q_info = restore_quarantined_clip(
                db,
                workspace,
                session.clip_asset_id,
                now=now,
                storage_dir=storage_dir,
                backend_dir=backend_dir,
            )
        elif override_verdict == "quarantined" and not is_currently_quarantined:
            try:
                q_info = quarantine_clip(
                    db,
                    workspace,
                    session.clip_asset_id,
                    reason=f"Owner panel override: {session.human_override_reason}",
                    panel_session_id=session.id,
                    now=now,
                    storage_dir=storage_dir,
                    backend_dir=backend_dir,
                )
            except QuarantineError as exc:
                q_info = {"skipped": True, "reason": str(exc)}

    db.add(session)
    db.flush()
    return serialize_session(
        db, session, clip_title=clip.title if clip else None, quarantine_record=q_info
    )


def list_panel_sessions(db, workspace: str, *, platform: str | None = None, limit: int = 30) -> list[dict]:
    query = (
        select(PanelSession, ClipAsset.title)
        .join(ClipAsset, ClipAsset.id == PanelSession.clip_asset_id)
        .where(PanelSession.workspace_id == workspace)
    )
    if platform:
        query = query.where(PanelSession.platform == platform)
    current = select(PanelSession.id, func.row_number().over(
        partition_by=(PanelSession.clip_asset_id,PanelSession.platform),
        order_by=(PanelSession.created_at.desc(),PanelSession.id.desc())).label("position")
    ).where(PanelSession.workspace_id==workspace).subquery()
    query = query.join(current,current.c.id==PanelSession.id).where(current.c.position==1)
    rows = db.execute(query.order_by(PanelSession.created_at.desc(),PanelSession.id.desc()).limit(limit)).all()
    return [serialize_session(db, s, clip_title=title) for s, title in rows]

def latest_session(db, workspace, clip_id, platform):
    return db.scalar(select(PanelSession).where(PanelSession.workspace_id==workspace,
        PanelSession.clip_asset_id==clip_id,PanelSession.platform==platform)
        .order_by(PanelSession.created_at.desc(),PanelSession.id.desc()).limit(1))


def require_nomination(db, workspace, clip_id, platform, path):
    from app.services.delivery_journal import DeliveryBlocked
    session = latest_session(db, workspace, clip_id, platform)
    if (
        not session
        or not session.vision_model
        or not session.media_sha256
        or session.human_override_verdict == "quarantined"
        or db.scalar(
            select(QuarantinedClip.id).where(
                QuarantinedClip.clip_asset_id == clip_id,
                QuarantinedClip.status == "quarantined",
            )
        )
    ):
        raise DeliveryBlocked("A current local vision nomination for this platform is required.")
    if local_inference.digest(path) != session.media_sha256:
        raise DeliveryBlocked("Panel quorum, threshold or media fingerprint failed.")
    owner_override_nominated = (
        session.human_override_verdict == "nominated"
        and bool((session.human_override_reason or "").strip())
        and session.human_override_at is not None
    )
    if owner_override_nominated:
        return session.media_sha256
    if session.verdict != "nominated":
        raise DeliveryBlocked("A current local vision nomination for this platform is required.")
    votes = db.scalars(
        select(PanelVote).where(
            PanelVote.session_id == session.id,
            PanelVote.judge_type == "ai_persona",
        )
    ).all()
    if not _vision_winner(session, votes):
        raise DeliveryBlocked("Panel quorum, threshold or media fingerprint failed.")
    return session.media_sha256
