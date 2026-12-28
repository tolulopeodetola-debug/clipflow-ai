import json
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from openai import OpenAI
from app.services.local_inference import VISION, local_client, local_enabled, local_json_chat
from app.services.text_tiling import (
    chunk_long_transcript,
    deduplicate_candidates,
    generate_tiling_candidates,
)
from app.services.youtube_import import load_video_signals

load_dotenv()

BACKEND_DIR = Path(__file__).resolve().parents[2]
TRANSCRIPT_DIR = BACKEND_DIR / "storage" / "transcripts"
CANDIDATE_DIR = BACKEND_DIR / "storage" / "candidates"

CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)

_model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


def get_client():
    if local_enabled():
        return local_client()
    api_key = os.getenv("OPENAI_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="OPENAI_API_KEY is not configured.",
        )

    return OpenAI(api_key=api_key)


def _profile_clipping_rules(video_id: str) -> dict:
    """Load profile-specific clipping bounds and editorial criteria when available."""
    try:
        from sqlalchemy import select
        from app.db.session import SessionLocal
        from app.models import ContentProfile, Video

        with SessionLocal() as db:
            profile = db.scalar(
                select(ContentProfile)
                .join(Video, Video.workspace_id == ContentProfile.workspace_id)
                .where(Video.id == video_id)
            )
            if profile is None:
                return {}
            from app.services.editorial_learning import review_patterns
            return {
                "review_hints": [p["hint"] for p in review_patterns(db, profile.workspace_id) if p["active"]],
                "niche": profile.niche,
                "category": profile.category,
                "min_clip_seconds": int(profile.min_clip_seconds),
                "max_clip_seconds": int(profile.max_clip_seconds),
                "selection_criteria": (profile.selection_criteria or "").strip(),
            }
    except Exception:
        return {}


def validate_candidate(candidate, video_duration, *, min_seconds: int | None = None, max_seconds: int | None = None):
    try:
        start = float(candidate["start"])
        end = float(candidate["end"])
        score = int(candidate["engagement_score"])
    except (KeyError, TypeError, ValueError):
        return None

    duration = end - start

    if start < 0 or end > video_duration:
        return None

    min_dur = min_seconds if min_seconds is not None else (12 if video_duration < 60 else 30)
    max_dur = max_seconds if max_seconds is not None else 90
    if video_duration < min_dur:
        min_dur = min(min_dur, 12)
    if duration < min_dur or duration > max_dur:
        return None

    if not 1 <= score <= 100:
        return None

    title = str(candidate.get("title", "")).strip()
    hook = str(candidate.get("hook", "")).strip()
    summary = str(candidate.get("summary", "")).strip()
    reason = str(candidate.get("reason", "")).strip()

    if not all([title, hook, summary, reason]):
        return None

    if duration < 45:
        duration_profile = "30-45 seconds"
    elif duration < 60:
        duration_profile = "45-60 seconds"
    else:
        duration_profile = "60-90 seconds"

    return {
        "start": round(start, 2),
        "end": round(end, 2),
        "duration_seconds": round(duration, 2),
        "duration_profile": duration_profile,
        "title": title,
        "hook": hook,
        "summary": summary,
        "reason": reason,
        "engagement_score": score,
    }


def detect_moments(video_id: str):
    try:
        video_id = str(uuid.UUID(video_id))
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    transcript_path = TRANSCRIPT_DIR / f"{video_id}.json"

    if not transcript_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Transcript not found. Transcribe the video first.",
        )

    try:
        with transcript_path.open("r", encoding="utf-8") as file:
            transcript = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not read transcript: {exc}",
        )

    segments = transcript.get("clean_segments") or transcript.get("segments")

    if not segments:
        raise HTTPException(
            status_code=422,
            detail="Transcript contains no usable speech segments.",
        )

    video_duration = float(transcript.get("duration_seconds", 0))

    if video_duration <= 0:
        raise HTTPException(
            status_code=422,
            detail="Transcript has an invalid video duration.",
        )

    transcript_text = "\n".join(
        f'[{segment["start"]:.2f} - {segment["end"]:.2f}] {segment["text"]}'
        for segment in segments
        if segment.get("text", "").strip()
    )

    if not transcript_text.strip():
        raise HTTPException(
            status_code=422,
            detail="Transcript contains no readable text.",
        )

    rules = _profile_clipping_rules(video_id)
    min_prompt = rules.get("min_clip_seconds") or (12 if video_duration < 60 else 30)
    max_prompt = rules.get("max_clip_seconds") or int(min(90, max(35, video_duration)))
    if video_duration < min_prompt:
        min_prompt = 12
    max_prompt = int(min(max_prompt, max(min_prompt + 5, video_duration)))
    niche_block = ""
    if rules.get("niche") or rules.get("selection_criteria"):
        niche_block = (
            f"\nCONTENT PROFILE BRAND:\n"
            f"- Category / Niche: {rules.get('category', '')} · {rules.get('niche', '')}\n"
            f"- Editorial Selection Criteria: {rules.get('selection_criteria') or 'Prioritize high-retention moments.'}\n"
        )

    if rules.get("review_hints"):
        niche_block += "Recent editorial preferences: " + " ".join(rules["review_hints"]) + "\n"
    signals = load_video_signals(video_id)
    chapters = signals.get("chapters") or []
    heatmap_peaks = signals.get("heatmap_peaks") or []
    signals_block = ""
    if chapters or heatmap_peaks:
        parts = ["\nSOURCE AUDIENCE & STRUCTURE SIGNALS (use as strong hints, grounded in transcript):"]
        if heatmap_peaks:
            peak_str = ", ".join(
                f"{p['start_time']:.1f}s–{p['end_time']:.1f}s (intensity {p['intensity']:.2f})"
                for p in heatmap_peaks[:6]
            )
            parts.append(f"- YouTube Most-Replayed peaks: {peak_str}")
        if chapters:
            chap_str = "; ".join(
                f"[{c['start_time']:.0f}s–{c['end_time']:.0f}s] {c['title']}"
                for c in chapters[:15]
            )
            parts.append(f"- YouTube Chapters: {chap_str}")
        signals_block = "\n".join(parts) + "\n"

    chunks = chunk_long_transcript(segments, max_chars=14_000)

    def _build_prompt(chunk_text: str, chunk_idx: int, chunk_total: int) -> str:
        part_note = (
            f" (Topic-aligned section {chunk_idx} of {chunk_total})"
            if chunk_total > 1
            else ""
        )
        return f"""
You are an expert short-form video editor and content strategist.

Analyze the timestamped transcript below{part_note} and identify the strongest
standalone moments that could become engaging TikTok videos, Instagram
Reels, Facebook Reels, and YouTube Shorts.

VIDEO DURATION: {video_duration:.2f} seconds
{niche_block}{signals_block}
YOUR TASK:
Find up to 10 strong clip candidates. Do not force 10 candidates if
the content does not support that many.

A good candidate should:
1. Make sense as a standalone clip.
2. Have a compelling opening or a strong moment near its beginning.
3. Contain a complete thought, story, explanation, argument, or payoff.
4. Have an interesting, surprising, useful, emotional, entertaining,
   controversial, or highly relatable element.
5. Avoid starting halfway through a sentence or ending before the
   thought is complete.
6. Be between {min_prompt} and {max_prompt} seconds long.
7. Have timestamps grounded in the supplied transcript.

DURATION DISTRIBUTION:
Prefer a mixture of:
- 30–45 seconds
- 45–60 seconds
- 60–90 seconds

Do not stretch a short idea just to meet a duration requirement.
Do not combine unrelated parts of the conversation.

TIMESTAMPS:
- Use the supplied timestamps.
- Start near the beginning of the relevant spoken thought.
- End after the thought or story reaches a natural conclusion.
- Do not invent timestamps beyond the video duration.

SCORING:
Give each candidate an engagement_score from 1 to 100.
Consider hook strength, standalone clarity, emotional impact,
curiosity, usefulness, and shareability.
Be selective. A high score should mean genuinely strong content.

Return valid JSON only, in exactly this structure:

{{
  "candidates": [
    {{
      "start": 12.5,
      "end": 57.2,
      "title": "Short descriptive title",
      "hook": "The opening line or hook for the clip",
      "summary": "What happens in this clip",
      "reason": "Why this moment is worth publishing",
      "engagement_score": 88
    }}
  ]
}}

If no strong candidates exist, return an empty candidates array.

TIMESTAMPED TRANSCRIPT:
{chunk_text}
"""

    try:
        client = None if local_enabled() else get_client()
        candidates = []
        chunk_total = len(chunks)

        for chunk_idx, chunk_segments in enumerate(chunks, start=1):
            chunk_text = "\n".join(
                f'[{segment["start"]:.2f} - {segment["end"]:.2f}] {segment["text"]}'
                for segment in chunk_segments
                if segment.get("text", "").strip()
            )
            if not chunk_text.strip():
                continue
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You identify high-quality standalone short-form "
                        "video moments. Follow the requested JSON schema "
                        "and never invent transcript content or timestamps."
                    ),
                },
                {
                    "role": "user",
                    "content": _build_prompt(chunk_text, chunk_idx, chunk_total),
                },
            ]
            if local_enabled():
                local_res = local_json_chat(messages, model=VISION, temperature=0.3, timeout=180)
                content = local_res["content"]
            else:
                response = client.chat.completions.create(
                    model=_model,
                    messages=messages,
                    response_format={"type": "json_object"},
                    temperature=0.3,
                    timeout=180,
                )
                content = response.choices[0].message.content

            if not content:
                raise ValueError("The AI returned an empty response.")

            ai_result = json.loads(content)
            raw_candidates = ai_result.get("candidates", [])

            if not isinstance(raw_candidates, list):
                raise ValueError("The AI returned an invalid candidates structure.")

            for candidate in raw_candidates:
                if not isinstance(candidate, dict):
                    continue

                validated = validate_candidate(
                    candidate,
                    video_duration,
                    min_seconds=rules.get("min_clip_seconds"),
                    max_seconds=rules.get("max_clip_seconds"),
                )

                if validated:
                    candidates.append(validated)

        segmentation_source = "llm_texttiling_chunked" if chunk_total > 1 else "llm"
        if not candidates and os.getenv("CLIPFLOW_TEXTTILING_FALLBACK", "1").strip() != "0":
            fallback_raw = generate_tiling_candidates(
                segments,
                video_duration,
                min_seconds=min_prompt,
                max_seconds=max_prompt,
                heatmap_peaks=heatmap_peaks,
                chapters=chapters,
            )
            for candidate in fallback_raw:
                validated = validate_candidate(
                    candidate,
                    video_duration,
                    min_seconds=rules.get("min_clip_seconds"),
                    max_seconds=rules.get("max_clip_seconds"),
                )
                if validated:
                    candidates.append(validated)
            if candidates:
                segmentation_source = "text_tiling_fallback"

        candidates = deduplicate_candidates(candidates)[:10]

        for index, candidate in enumerate(candidates, start=1):
            candidate["candidate_id"] = f"{video_id}_{index}"

        result = {
            "video_id": video_id,
            "video_duration_seconds": round(video_duration, 2),
            "model": VISION if local_enabled() else _model,
            "segmentation_source": segmentation_source,
            "chunk_count": chunk_total,
            "signals_used": {
                "chapters": len(chapters),
                "heatmap_peaks": len(heatmap_peaks),
            },
            "candidate_count": len(candidates),
            "candidates": candidates,
            "status": "moments_detected",
        }

        output_path = CANDIDATE_DIR / f"{video_id}.json"

        with output_path.open("w", encoding="utf-8") as file:
            json.dump(result, file, indent=2, ensure_ascii=False)

        return result

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"AI moment detection failed: {str(exc)}",
        )


def get_detected_moments(video_id: str):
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

    try:
        with candidate_path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("Invalid candidate data structure.")

        candidates = data.get("candidates", [])

        if not isinstance(candidates, list):
            raise ValueError("Invalid candidates structure.")

        return data

    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve candidates: {exc}",
        )

