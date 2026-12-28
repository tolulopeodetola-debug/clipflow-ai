
import json
import uuid
from pathlib import Path

from fastapi import HTTPException
from app.services.caption_layout import (
    CaptionLayoutError,
    layout_caption_group,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
TRANSCRIPT_DIR = BACKEND_DIR / "storage" / "transcripts"
CANDIDATE_DIR = BACKEND_DIR / "storage" / "candidates"
CAPTION_DIR = BACKEND_DIR / "storage" / "captions"

CAPTION_DIR.mkdir(parents=True, exist_ok=True)


PLATFORM_PROFILES = {
    "vertical": {
        "play_res_x": 1080,
        "play_res_y": 1920,
        "font_name": "Verdana",
        "font_path": "/System/Library/Fonts/Supplemental/Verdana Bold.ttf",
        "font_size": 76,
        "margin_left": 100,
        "margin_right": 150,
        "margin_vertical": 570,
        "outline": 5,
        "shadow": 2,
        "alignment": 2,
        "group_size": 4,
        "line_spacing": 8,
        "max_lines": 3,
        "safety_buffer": 20,
    }
}


def ass_time(seconds: float) -> str:
    total_cs = max(0, round(seconds * 100))
    hours, remainder = divmod(total_cs, 360000)
    minutes, remainder = divmod(remainder, 6000)
    whole_seconds, centiseconds = divmod(remainder, 100)

    return (
        f"{hours}:{minutes:02d}:"
        f"{whole_seconds:02d}.{centiseconds:02d}"
    )


def escape_ass_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
    )


def wrap_caption_group(group, profile):
    """
    Arrange caption words into lines using pixel-aware font measurements.

    Args:
        group: A list of word dictionaries containing a "text" field.
        profile: Caption layout configuration, including font path,
                 font size, available width, outline, shadow and max lines.

    Returns:
        CaptionLayout: The calculated caption layout.

    Raises:
        ValueError: If the group is empty, malformed, or cannot fit
                    within the configured layout constraints.
    """
    if not isinstance(group, list) or not group:
        raise ValueError("Caption group must be a non-empty list.")

    words = []

    for index, word in enumerate(group):
        if not isinstance(word, dict):
            raise ValueError(
                f"Caption word at index {index} must be a dictionary."
            )

        text = word.get("text")

        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"Caption word at index {index} has invalid text."
            )

        words.append(text.strip())

    try:
        layout = layout_caption_group(
            words=words,
            profile=profile,
        )

    except CaptionLayoutError as exc:
        raise ValueError(
            f"Unable to lay out caption group "
            f"'{ ' '.join(words) }': {exc}"
        ) from exc

    return layout


def build_caption_text(group, active_index, profile):
    """
    Build ASS caption text using pixel-aware line breaks.

    By default the active word is yellow.
    All other words are white.
    """
    layout = wrap_caption_group(group, profile)

    caption_lines = []
    word_index = 0

    for line in layout.lines:
        line_parts = []
        line_word_count = len(line.split())

        for _ in range(line_word_count):
            word = group[word_index]
            text = escape_ass_text(word["text"])

            if word_index == active_index and profile.get("highlight", "00FFFF"):
                color = profile.get("highlight", "00FFFF")
                text = (
                    r"{\c&H" + color + "&}"
                    + text
                    + r"{\c&HFFFFFF&}"
                )

            line_parts.append(text)
            word_index += 1

        caption_lines.append(" ".join(line_parts))

    if word_index != len(group):
        raise ValueError(
            "Caption layout word count does not match "
            "the original caption group."
        )

    return r"\N".join(caption_lines), len(layout.lines)


def create_caption_file(
    video_id: str,
    candidate_id: str,
    platform: str = "vertical",
    caption_style: str = "bold_yellow",
):
    try:
        video_id = str(uuid.UUID(video_id))
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    if platform not in PLATFORM_PROFILES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported caption profile: {platform}",
        )

    profile = PLATFORM_PROFILES[platform].copy()
    if caption_style == "neon_cyan":
        profile["highlight"] = "FFFF00"
    elif caption_style in ("clean_white", "minimal_lower"):
        profile["highlight"] = None
        if caption_style == "minimal_lower":
            profile.update(font_size=58, margin_vertical=440, outline=3)

    transcript_path = TRANSCRIPT_DIR / f"{video_id}.json"
    candidate_path = CANDIDATE_DIR / f"{video_id}.json"

    if not transcript_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Transcript not found.",
        )

    if not candidate_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Candidates not found.",
        )

    with transcript_path.open("r", encoding="utf-8") as file:
        transcript = json.load(file)

    with candidate_path.open("r", encoding="utf-8") as file:
        candidate_data = json.load(file)

    candidate = next(
        (
            item for item in candidate_data.get("candidates", [])
            if item.get("candidate_id") == candidate_id
        ),
        None,
    )

    if not candidate:
        raise HTTPException(
            status_code=404,
            detail="Candidate not found.",
        )

    start = float(candidate["start"])
    end = float(candidate["end"])
    clip_duration = end - start

    if clip_duration <= 0:
        raise HTTPException(
            status_code=422,
            detail="Candidate has an invalid duration.",
        )

    words = transcript.get("words", [])

    if not words:
        raise HTTPException(
            status_code=422,
            detail="Word-level timestamps are missing. Transcribe again.",
        )

    clip_words = []

    for word in words:
        word_start = float(word["start"])
        word_end = float(word["end"])

        if word_end <= start or word_start >= end:
            continue

        clip_words.append({
            "start": max(0, word_start - start),
            "end": min(clip_duration, word_end - start),
            "text": str(word["text"]).strip(),
        })

    clip_words = [
        word for word in clip_words
        if word["text"] and word["end"] > word["start"]
    ]

    if not clip_words:
        raise HTTPException(
            status_code=422,
            detail="No words overlap this clip.",
        )

    events = []
    group_size = profile["group_size"]
    max_lines_used = 1

    # Keep the next phrase off screen during pauses detected by the QC silence window.
    group_start = 0
    while group_start < len(clip_words):
        group_end = group_start + 1
        while group_end < min(group_start + group_size, len(clip_words)):
            if clip_words[group_end]["start"] - clip_words[group_end - 1]["end"] >= 0.5:
                break
            group_end += 1
        group = clip_words[group_start:group_end]
        group_start = group_end

        for index, active_word in enumerate(group):
            event_start = active_word["start"]

            if index + 1 < len(group):
                event_end = group[index + 1]["start"]

            elif group_end < len(clip_words):
                next_group_start = clip_words[
                    group_end
                ]["start"]

                event_end = min(
                    group[-1]["end"],
                    next_group_start - 0.03 if next_group_start - event_start >= 0.04
                    else next_group_start,
                )

            else:
                event_end = group[-1]["end"]

            event_end = min(event_end, clip_duration)

            if event_end <= event_start or ass_time(event_end) == ass_time(event_start):
                continue

            caption_text, line_count = build_caption_text(
                group=group,
                active_index=index,
                profile=profile,
            )

            max_lines_used = max(
                max_lines_used,
                line_count,
            )

            events.append(
                f"Dialogue: 0,"
                f"{ass_time(event_start)},"
                f"{ass_time(event_end)},"
                f"Caption,,0,0,0,,{caption_text}"
            )

    if not events:
        raise HTTPException(status_code=422, detail="No words have displayable caption timing.")

    header = f"""[Script Info]
Title: ClipFlow AI Adaptive Captions
ScriptType: v4.00+
PlayResX: {profile["play_res_x"]}
PlayResY: {profile["play_res_y"]}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{profile["font_name"]},{profile["font_size"]},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{profile["outline"]},{profile["shadow"]},{profile["alignment"]},{profile["margin_left"]},{profile["margin_right"]},{profile["margin_vertical"]},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    output_path = CAPTION_DIR / f"{candidate_id}_{platform}.ass"

    with output_path.open("w", encoding="utf-8") as file:
        file.write(header)
        file.write("\n".join(events))
        file.write("\n")

    return {
        "video_id": video_id,
        "candidate_id": candidate_id,
        "platform": platform,
        "caption_file": str(output_path),
        "word_count": len(clip_words),
        "caption_event_count": len(events),
        "group_size": group_size,
        "maximum_lines": max_lines_used,
        "status": "captions_generated",
    }
