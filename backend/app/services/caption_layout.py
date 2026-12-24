
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Sequence

from PIL import ImageFont


DEFAULT_PROFILE = {
    "play_res_x": 1080,
    "play_res_y": 1920,
    "font_name": "Verdana",
    "font_path": "/System/Library/Fonts/Supplemental/Verdana Bold.ttf",
    "font_size": 76,
    "margin_left": 100,
    "margin_right": 150,
    "outline": 5,
    "shadow": 2,
    "line_spacing": 8,
    "max_lines": 3,
    "safety_buffer": 20,
}


class CaptionLayoutError(ValueError):
    """Raised when a caption group cannot fit within the configured layout."""


@dataclass(frozen=True)
class CaptionLayout:
    lines: tuple[str, ...]
    line_widths: tuple[float, ...]
    text_width: float
    block_width: float
    block_height: float
    available_width: float
    available_text_width: float
    line_heights: tuple[int, ...]
    fits: bool


def load_caption_font(
    profile: dict[str, Any] | None = None,
) -> ImageFont.FreeTypeFont:
    settings = {**DEFAULT_PROFILE, **(profile or {})}
    font_path = Path(settings["font_path"])

    if not font_path.is_file():
        raise FileNotFoundError(
            f"Caption font not found: {font_path}\n"
            "Set 'font_path' to a valid .ttf file."
        )

    return ImageFont.truetype(
        str(font_path),
        size=int(settings["font_size"]),
    )


def measure_text(
    text: str,
    font: ImageFont.FreeTypeFont,
) -> tuple[float, int]:
    if not text:
        return 0.0, 0

    width = float(font.getlength(text))
    left, top, right, bottom = font.getbbox(text)
    height = max(0, bottom - top)

    return width, height


def _available_dimensions(
    profile: dict[str, Any],
) -> tuple[float, float]:
    available_width = (
        float(profile["play_res_x"])
        - float(profile["margin_left"])
        - float(profile["margin_right"])
    )

    decoration_allowance = (
        2.0 * float(profile["outline"])
        + 2.0 * float(profile["shadow"])
    )

    safety_buffer = float(profile["safety_buffer"])

    available_text_width = (
        available_width - decoration_allowance - safety_buffer
    )

    if available_width <= 0 or available_text_width <= 0:
        raise CaptionLayoutError(
            "Caption margins, outline, shadow, and safety buffer "
            "leave no usable width."
        )

    return available_width, available_text_width


def _build_result(
    lines: Sequence[str],
    font: ImageFont.FreeTypeFont,
    profile: dict[str, Any],
    available_width: float,
    available_text_width: float,
) -> CaptionLayout:
    measurements = [
        measure_text(line, font)
        for line in lines
    ]

    line_widths = tuple(width for width, _ in measurements)
    line_heights = tuple(height for _, height in measurements)

    text_width = max(line_widths, default=0.0)

    outline = float(profile["outline"])
    shadow = float(profile["shadow"])
    safety_buffer = float(profile["safety_buffer"])

    block_width = (
        text_width
        + (2.0 * outline)
        + (2.0 * shadow)
    )

    text_height = sum(line_heights)

    if len(lines) > 1:
        text_height += (
            float(profile["line_spacing"]) * (len(lines) - 1)
        )

    block_height = (
        text_height
        + (2.0 * outline)
        + (2.0 * shadow)
    )

    fits = (
        block_width + safety_buffer <= available_width
        and len(lines) <= int(profile["max_lines"])
    )

    return CaptionLayout(
        lines=tuple(lines),
        line_widths=line_widths,
        text_width=text_width,
        block_width=block_width,
        block_height=block_height,
        available_width=available_width,
        available_text_width=available_text_width,
        line_heights=line_heights,
        fits=fits,
    )


def _find_balanced_partition(
    words: Sequence[str],
    font: ImageFont.FreeTypeFont,
    available_text_width: float,
    line_count: int,
) -> list[str] | None:
    """
    Find the most balanced valid partition for an exact line count.

    Words remain intact. Among valid partitions, minimize the difference
    between the widest and narrowest line.
    """
    if line_count > len(words):
        return None

    best_lines = None
    best_score = None

    # Each combination represents the word boundaries between lines.
    for boundaries in combinations(
        range(1, len(words)),
        line_count - 1,
    ):
        split_points = (0, *boundaries, len(words))

        lines = [
            " ".join(words[split_points[i]:split_points[i + 1]])
            for i in range(line_count)
        ]

        widths = [
            measure_text(line, font)[0]
            for line in lines
        ]

        if any(width > available_text_width for width in widths):
            continue

        # Prefer visually balanced lines; use the widest line as
        # a tie-breaker to avoid unnecessarily wide caption blocks.
        score = (
            max(widths) - min(widths),
            max(widths),
        )

        if best_score is None or score < best_score:
            best_score = score
            best_lines = lines

    return best_lines


def layout_caption_group(
    words: Sequence[str],
    profile: dict[str, Any] | None = None,
) -> CaptionLayout:
    """
    Arrange words into one, two, or three balanced caption lines.

    Layout priority:
        1. One line, if it fits.
        2. Two balanced lines, if possible.
        3. Three balanced lines, if necessary.

    Words are never split and the configured font size is not reduced.
    """
    settings = {**DEFAULT_PROFILE, **(profile or {})}

    cleaned_words = [
        str(word).strip()
        for word in words
        if str(word).strip()
    ]

    if not cleaned_words:
        raise CaptionLayoutError("Caption group cannot be empty.")

    max_lines = int(settings["max_lines"])

    if max_lines < 1 or max_lines > 3:
        raise CaptionLayoutError(
            "max_lines must be between 1 and 3."
        )

    font = load_caption_font(settings)

    available_width, available_text_width = (
        _available_dimensions(settings)
    )

    # Fail early if an individual word cannot fit on any line.
    for word in cleaned_words:
        word_width, _ = measure_text(word, font)

        if word_width > available_text_width:
            raise CaptionLayoutError(
                f"The word '{word}' is too wide to fit. "
                f"Measured: {word_width:.1f}px; "
                f"available: {available_text_width:.1f}px."
            )

    # First preference: one line.
    full_line = " ".join(cleaned_words)
    full_width, _ = measure_text(full_line, font)

    if full_width <= available_text_width:
        result = _build_result(
            [full_line],
            font,
            settings,
            available_width,
            available_text_width,
        )

        if result.fits:
            return result

    # Next preference: two lines, then three.
    for line_count in range(2, min(max_lines, len(cleaned_words)) + 1):
        lines = _find_balanced_partition(
            words=cleaned_words,
            font=font,
            available_text_width=available_text_width,
            line_count=line_count,
        )

        if lines is None:
            continue

        result = _build_result(
            lines,
            font,
            settings,
            available_width,
            available_text_width,
        )

        if result.fits:
            return result

    raise CaptionLayoutError(
        f"No valid layout found using up to {max_lines} lines. "
        f"Available text width: {available_text_width:.1f}px."
    )


def layout_to_dict(
    layout: CaptionLayout,
) -> dict[str, Any]:
    return {
        "lines": list(layout.lines),
        "line_widths": [
            round(width, 1)
            for width in layout.line_widths
        ],
        "text_width": round(layout.text_width, 1),
        "block_width": round(layout.block_width, 1),
        "block_height": round(layout.block_height, 1),
        "available_width": round(layout.available_width, 1),
        "available_text_width": round(
            layout.available_text_width, 1
        ),
        "line_heights": list(layout.line_heights),
        "fits": layout.fits,
    }


if __name__ == "__main__":
    examples = [
        ["I", "am", "fine"],
        ["This", "is", "extraordinary"],
        ["The", "algorithm", "works"],
        ["We", "need", "to", "understand"],
        ["walks", "in", "separately,", "oftentimes"],
        ["they", "start", "grabbing", "expensive"],
        ["over", "again", "because", "eventually"],
        ["different", "Lululemon", "stores", "and"],
        ["collecting", "evidence", "against", "them."],
        ["And", "they", "immediately", "contact"],
        ["Anyway,", "eventually", "Jay", "Icon"],
    ]

    for words in examples:
        print(f"\nOriginal: {' '.join(words)}")

        try:
            result = layout_caption_group(words)

            for index, line in enumerate(result.lines):
                print(
                    f"  Line {index + 1}: {line} "
                    f"({result.line_widths[index]:.1f}px)"
                )

            print(
                f"  Block: {result.block_width:.1f} × "
                f"{result.block_height:.1f}px"
            )
            print(f"  Fits: {result.fits}")

        except CaptionLayoutError as exc:
            print(f"  INVALID: {exc}")
