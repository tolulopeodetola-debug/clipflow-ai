
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


DEFAULT_POSITION_PROFILE = {
    "play_res_x": 1080,
    "play_res_y": 1920,
    "alignment": 2,
    "margin_vertical": 570,
    "outline": 5,
    "shadow": 2,
}


class CaptionPositionError(ValueError):
    """Raised when a caption cannot be positioned within the video frame."""


@dataclass(frozen=True)
class CaptionPosition:
    alignment: int
    anchor_x: float
    anchor_y: float
    top: float
    bottom: float
    left: float
    right: float
    center_x: float
    center_y: float
    block_width: float
    block_height: float
    fits_vertical: bool
    fits_horizontal: bool


def calculate_caption_position(
    block_width: float,
    block_height: float,
    profile: dict[str, Any] | None = None,
) -> CaptionPosition:
    """
    Calculate the caption rectangle and ASS anchor position.

    ASS alignment:
        1-3: bottom left/center/right
        4-6: middle left/center/right
        7-9: top left/center/right

    This implementation supports bottom-center alignment (2).
    """
    settings = {**DEFAULT_POSITION_PROFILE, **(profile or {})}

    frame_width = float(settings["play_res_x"])
    frame_height = float(settings["play_res_y"])
    alignment = int(settings["alignment"])
    margin_vertical = float(settings["margin_vertical"])

    if alignment != 2:
        raise CaptionPositionError(
            "This positioning implementation currently supports "
            "ASS bottom-center alignment (2) only."
        )

    if block_width <= 0 or block_height <= 0:
        raise CaptionPositionError(
            "Caption block width and height must be greater than zero."
        )

    if block_width > frame_width:
        raise CaptionPositionError(
            f"Caption width ({block_width:.1f}px) exceeds "
            f"frame width ({frame_width:.1f}px)."
        )

    if margin_vertical < 0 or margin_vertical >= frame_height:
        raise CaptionPositionError("Invalid vertical margin.")

    # ASS bottom-center alignment uses the bottom margin as its anchor.
    anchor_x = frame_width / 2.0
    anchor_y = frame_height - margin_vertical

    # Center the block horizontally around the anchor.
    left = anchor_x - (block_width / 2.0)
    right = anchor_x + (block_width / 2.0)

    # The block extends upward from the bottom anchor.
    bottom = anchor_y
    top = bottom - block_height

    center_x = (left + right) / 2.0
    center_y = (top + bottom) / 2.0

    fits_horizontal = left >= 0 and right <= frame_width
    fits_vertical = top >= 0 and bottom <= frame_height

    if not fits_vertical:
        raise CaptionPositionError(
            f"Caption extends outside the vertical frame. "
            f"Top: {top:.1f}px, bottom: {bottom:.1f}px, "
            f"frame height: {frame_height:.1f}px."
        )

    if not fits_horizontal:
        raise CaptionPositionError(
            f"Caption extends outside the horizontal frame. "
            f"Left: {left:.1f}px, right: {right:.1f}px, "
            f"frame width: {frame_width:.1f}px."
        )

    return CaptionPosition(
        alignment=alignment,
        anchor_x=anchor_x,
        anchor_y=anchor_y,
        top=top,
        bottom=bottom,
        left=left,
        right=right,
        center_x=center_x,
        center_y=center_y,
        block_width=block_width,
        block_height=block_height,
        fits_vertical=fits_vertical,
        fits_horizontal=fits_horizontal,
    )


def position_to_dict(position: CaptionPosition) -> dict[str, Any]:
    """Return JSON-friendly positioning metadata."""
    return {
        "alignment": position.alignment,
        "anchor": {
            "x": round(position.anchor_x, 1),
            "y": round(position.anchor_y, 1),
        },
        "rectangle": {
            "left": round(position.left, 1),
            "top": round(position.top, 1),
            "right": round(position.right, 1),
            "bottom": round(position.bottom, 1),
        },
        "center": {
            "x": round(position.center_x, 1),
            "y": round(position.center_y, 1),
        },
        "block_width": round(position.block_width, 1),
        "block_height": round(position.block_height, 1),
        "fits_vertical": position.fits_vertical,
        "fits_horizontal": position.fits_horizontal,
    }


if __name__ == "__main__":
    examples = [
        ("One-line caption", 401.3, 73.0),
        ("Two-line caption", 599.7, 154.0),
    ]

    for name, width, height in examples:
        position = calculate_caption_position(width, height)

        print(f"\n{name}")
        print(f"  Top: {position.top:.1f}px")
        print(f"  Bottom: {position.bottom:.1f}px")
        print(f"  Left: {position.left:.1f}px")
        print(f"  Right: {position.right:.1f}px")
        print(f"  Center Y: {position.center_y:.1f}px")
        print(f"  Fits vertical: {position.fits_vertical}")
        print(f"  Fits horizontal: {position.fits_horizontal}")
