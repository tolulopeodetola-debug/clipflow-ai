import argparse
import json
from pathlib import Path


# Caption boxes use normalized coordinates (0 to 1).
# Coordinates describe the top-left corner, width and height.
CAPTION_ZONES = {
    "upper": {
        "x": 0.10,
        "y": 0.12,
        "width": 0.80,
        "height": 0.14,
    },
    "middle": {
        "x": 0.10,
        "y": 0.43,
        "width": 0.80,
        "height": 0.14,
    },
    "lower": {
        "x": 0.10,
        "y": 0.72,
        "width": 0.80,
        "height": 0.14,
    },
}

MIN_FACE_AREA = 0.01
FACE_PADDING = 0.035
POSITION_SWITCH_PENALTY = 0.08


def calculate_overlap(box_a: dict, box_b: dict) -> float:
    """Calculate intersection area divided by caption box area."""

    ax1 = box_a["x"]
    ay1 = box_a["y"]
    ax2 = ax1 + box_a["width"]
    ay2 = ay1 + box_a["height"]

    bx1 = box_b["x"]
    by1 = box_b["y"]
    bx2 = bx1 + box_b["width"]
    by2 = by1 + box_b["height"]

    intersection_width = max(
        0.0,
        min(ax2, bx2) - max(ax1, bx1),
    )

    intersection_height = max(
        0.0,
        min(ay2, by2) - max(ay1, by1),
    )

    intersection_area = intersection_width * intersection_height
    caption_area = box_a["width"] * box_a["height"]

    if caption_area <= 0:
        return 0.0

    return intersection_area / caption_area


def expand_face_box(face: dict, padding: float) -> dict:
    """Expand a face box to create a visual safety margin."""

    return {
        "x": max(0.0, face["x"] - padding),
        "y": max(0.0, face["y"] - padding),
        "width": min(
            1.0 - max(0.0, face["x"] - padding),
            face["width"] + 2 * padding,
        ),
        "height": min(
            1.0 - max(0.0, face["y"] - padding),
            face["height"] + 2 * padding,
        ),
    }


def filter_significant_faces(
    faces: list,
    minimum_area: float = MIN_FACE_AREA,
) -> list:
    """Remove tiny detections that are unlikely to be meaningful."""

    significant = []

    for face in faces:
        normalized = face["normalized"]

        area = (
            normalized["width"]
            * normalized["height"]
        )

        if area >= minimum_area:
            significant.append(normalized)

    return significant


def score_caption_zone(
    zone: dict,
    faces: list,
) -> float:
    """
    Lower scores are better.

    Face overlap receives a large penalty.
    Near-overlap receives a smaller penalty.
    """

    score = 0.0

    for face in faces:
        padded_face = expand_face_box(
            face,
            FACE_PADDING,
        )

        overlap = calculate_overlap(
            zone,
            padded_face,
        )

        if overlap > 0:
            score += 100.0 * overlap

    return score


def select_caption_zone(
    faces: list,
    previous_zone: str | None = None,
) -> dict:
    """Choose the least obstructed caption zone."""

    scores = {}

    for zone_name, zone in CAPTION_ZONES.items():
        score = score_caption_zone(zone, faces)

        # Avoid unnecessary position changes.
        if previous_zone and zone_name != previous_zone:
            score += POSITION_SWITCH_PENALTY

        scores[zone_name] = round(score, 4)

    selected_zone = min(
        scores,
        key=scores.get,
    )

    return {
        "selected_zone": selected_zone,
        "zone": CAPTION_ZONES[selected_zone],
        "scores": scores,
    }


def analyze_caption_placements(
    face_analysis_path: str,
    output_path: str,
) -> dict:
    source = Path(face_analysis_path)

    if not source.exists():
        raise FileNotFoundError(
            f"Face analysis file not found: {source}"
        )

    data = json.loads(
        source.read_text(encoding="utf-8")
    )

    results = []
    previous_zone = None

    for frame in data["frames"]:
        significant_faces = filter_significant_faces(
            frame["faces"]
        )

        placement = select_caption_zone(
            significant_faces,
            previous_zone,
        )

        previous_zone = placement["selected_zone"]

        results.append({
            "timestamp_seconds": frame["timestamp_seconds"],
            "significant_face_count": len(significant_faces),
            "selected_zone": placement["selected_zone"],
            "zone_coordinates": placement["zone"],
            "scores": placement["scores"],
        })

    output = {
        "source": str(source),
        "video_duration_seconds": data["duration_seconds"],
        "frames_analyzed": len(results),
        "zones": CAPTION_ZONES,
        "placements": results,
    }

    destination = Path(output_path)
    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    destination.write_text(
        json.dumps(output, indent=2),
        encoding="utf-8",
    )

    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Calculate face-aware caption positions."
    )

    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)

    args = parser.parse_args()

    result = analyze_caption_placements(
        face_analysis_path=args.input,
        output_path=args.output,
    )

    print("\nCaption placement analysis completed")
    print(f"Frames analyzed: {result['frames_analyzed']}")
    print(f"Results saved to: {args.output}")

    print("\nPLACEMENT SUMMARY")

    for placement in result["placements"]:
        print(
            f"{placement['timestamp_seconds']:5.1f}s | "
            f"faces: {placement['significant_face_count']} | "
            f"zone: {placement['selected_zone']}"
        )
