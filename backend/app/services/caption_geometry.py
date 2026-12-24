
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.services.caption_layout import (
    CaptionLayoutError,
    DEFAULT_PROFILE as LAYOUT_DEFAULTS,
    layout_caption_group,
    layout_to_dict,
)
from app.services.caption_positioning import (
    CaptionPositionError,
    DEFAULT_POSITION_PROFILE,
    calculate_caption_position,
    position_to_dict,
)


DEFAULT_GROUP_SIZE = 4

# Warn when a caption rectangle comes within this distance of a frame edge.
EDGE_WARNING_PX = 48


def load_transcript(transcript_path: Path) -> dict[str, Any]:
    if not transcript_path.is_file():
        raise FileNotFoundError(f"Transcript not found: {transcript_path}")

    with transcript_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Transcript JSON must contain an object.")

    if not isinstance(data.get("words"), list):
        raise ValueError("Transcript must contain a 'words' list.")

    return data


def validate_word_entries(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize transcript words without changing their order."""
    normalized = []

    for index, word in enumerate(words):
        if not isinstance(word, dict):
            raise ValueError(f"Word entry {index} is not an object.")

        required = ("start", "end", "text")
        missing = [key for key in required if key not in word]

        if missing:
            raise ValueError(
                f"Word entry {index} is missing fields: {missing}"
            )

        try:
            start = float(word["start"])
            end = float(word["end"])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Word entry {index} has invalid timestamps."
            ) from exc

        text = str(word["text"]).strip()

        if not text:
            raise ValueError(f"Word entry {index} has empty text.")

        if start < 0 or end < start:
            raise ValueError(
                f"Word entry {index} has invalid timing: {start}–{end}."
            )

        normalized.append({
            "start": start,
            "end": end,
            "text": text,
            "source_index": index,
        })

    return normalized


def group_words(
    words: list[dict[str, Any]],
    group_size: int = DEFAULT_GROUP_SIZE,
) -> list[list[dict[str, Any]]]:
    """Group consecutive transcript words without reordering them."""
    if group_size < 1:
        raise ValueError("group_size must be at least 1.")

    return [
        words[index:index + group_size]
        for index in range(0, len(words), group_size)
    ]


def analyze_caption_group(
    group: list[dict[str, Any]],
    group_index: int,
    layout_profile: dict[str, Any] | None = None,
    position_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate layout and position for one timed caption group."""
    text_words = [word["text"] for word in group]
    caption_text = " ".join(text_words)

    start = group[0]["start"]
    end = group[-1]["end"]

    result: dict[str, Any] = {
        "group_index": group_index,
        "text": caption_text,
        "start": start,
        "end": end,
        "duration": round(end - start, 3),
        "word_count": len(group),
        "source_word_indices": [
            word["source_index"] for word in group
        ],
        "status": "valid",
        "warnings": [],
    }

    try:
        layout = layout_caption_group(
            text_words,
            profile=layout_profile,
        )

        position = calculate_caption_position(
            block_width=layout.block_width,
            block_height=layout.block_height,
            profile=position_profile,
        )

        result["layout"] = layout_to_dict(layout)
        result["position"] = position_to_dict(position)

        frame_width = float(
            (position_profile or DEFAULT_POSITION_PROFILE)["play_res_x"]
        )
        frame_height = float(
            (position_profile or DEFAULT_POSITION_PROFILE)["play_res_y"]
        )

        edge_clearances = {
            "left": position.left,
            "right": frame_width - position.right,
            "top": position.top,
            "bottom": frame_height - position.bottom,
        }

        result["edge_clearances"] = {
            key: round(value, 1)
            for key, value in edge_clearances.items()
        }

        close_edges = [
            edge
            for edge, clearance in edge_clearances.items()
            if clearance < EDGE_WARNING_PX
        ]

        if close_edges:
            result["warnings"].append(
                "Caption is close to frame edge(s): "
                + ", ".join(close_edges)
            )

        if not layout.fits:
            result["status"] = "invalid"
            result["warnings"].append(
                "Caption layout exceeds its configured bounds."
            )

    except (CaptionLayoutError, CaptionPositionError) as exc:
        result["status"] = "invalid"
        result["error"] = str(exc)

    return result


def build_geometry_report(
    transcript: dict[str, Any],
    group_size: int = DEFAULT_GROUP_SIZE,
    layout_profile: dict[str, Any] | None = None,
    position_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a complete geometry report for a transcript."""
    words = validate_word_entries(transcript["words"])
    groups = group_words(words, group_size)

    results = [
        analyze_caption_group(
            group=group,
            group_index=index,
            layout_profile=layout_profile,
            position_profile=position_profile,
        )
        for index, group in enumerate(groups)
    ]

    valid_count = sum(item["status"] == "valid" for item in results)
    invalid_count = len(results) - valid_count
    warning_count = sum(bool(item["warnings"]) for item in results)

    valid_widths = [
        item["layout"]["block_width"]
        for item in results
        if item["status"] == "valid"
    ]

    valid_heights = [
        item["layout"]["block_height"]
        for item in results
        if item["status"] == "valid"
    ]

    return {
        "video_id": transcript.get("video_id"),
        "transcript_duration_seconds": transcript.get("duration_seconds"),
        "configuration": {
            "group_size": group_size,
            "frame_width": (layout_profile or LAYOUT_DEFAULTS)["play_res_x"],
            "frame_height": (position_profile or DEFAULT_POSITION_PROFILE)[
                "play_res_y"
            ],
            "edge_warning_threshold_px": EDGE_WARNING_PX,
        },
        "summary": {
            "total_words": len(words),
            "total_caption_groups": len(results),
            "valid_groups": valid_count,
            "invalid_groups": invalid_count,
            "groups_with_warnings": warning_count,
            "maximum_block_width": (
                round(max(valid_widths), 1) if valid_widths else None
            ),
            "maximum_block_height": (
                round(max(valid_heights), 1) if valid_heights else None
            ),
        },
        "caption_groups": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate caption layout and positioning for a transcript."
    )
    parser.add_argument(
        "--transcript",
        required=True,
        help="Path to the transcription JSON file.",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Path where the geometry report JSON will be saved.",
    )
    parser.add_argument(
        "--group-size",
        type=int,
        default=DEFAULT_GROUP_SIZE,
        help="Number of words per caption group. Default: 4.",
    )

    args = parser.parse_args()

    transcript_path = Path(args.transcript)
    output_path = Path(args.output)

    transcript = load_transcript(transcript_path)

    report = build_geometry_report(
        transcript=transcript,
        group_size=args.group_size,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=2, ensure_ascii=False)

    summary = report["summary"]

    print("\nCAPTION GEOMETRY REPORT")
    print("=" * 45)
    print(f"Video ID:             {report['video_id']}")
    print(f"Total words:          {summary['total_words']}")
    print(f"Caption groups:       {summary['total_caption_groups']}")
    print(f"Valid groups:         {summary['valid_groups']}")
    print(f"Invalid groups:       {summary['invalid_groups']}")
    print(f"Groups with warnings: {summary['groups_with_warnings']}")
    print(f"Maximum block width:  {summary['maximum_block_width']}px")
    print(f"Maximum block height: {summary['maximum_block_height']}px")
    print(f"\nReport saved to: {output_path}")

    invalid_groups = [
        item for item in report["caption_groups"]
        if item["status"] == "invalid"
    ]

    if invalid_groups:
        print("\nINVALID CAPTION GROUPS")
        for item in invalid_groups[:20]:
            print(
                f"  Group {item['group_index']}: "
                f"{item['text']} — {item.get('error', 'Invalid geometry')}"
            )


if __name__ == "__main__":
    main()
