"""Universal offline media and metadata preflight across all six V1 platforms."""
from fastapi import HTTPException

from app.services.reels_preflight import evaluate as evaluate_reels, inspect as inspect_media


def evaluate_platform(platform: str, media: dict, *, title: str = "", description: str = "") -> dict:
    """Evaluate local ffprobe media and metadata constraints for any V1 platform."""
    if platform in {"Instagram Reels", "Facebook Reels"}:
        result = evaluate_reels(platform, media)
        caption = (description or title or "").strip()
        result["checks"]["Caption <= 2200 chars"] = len(caption) <= 2200
        result["all_passed"] = all(result["checks"].values())
        return result

    vertical = bool(media["square_pixels"] and media["width"] * 16 == media["height"] * 9)

    if platform == "YouTube Shorts":
        clean_title = (title or "").strip()
        checks = {
            "H.264 or HEVC": media["video"] in {"h264", "hevc"},
            "AAC audio": media["audio"] == "aac",
            "9:16 vertical frame": vertical,
            "Duration <= 180 seconds": 0 < media["duration"] <= 180,
            "Title 1–100 chars without <>": (
                1 <= len(clean_title) <= 100 and not any(c in clean_title for c in "<>")
            ),
            "Description <= 5000 bytes without <>": (
                len((description or "").encode()) <= 5000
                and not any(c in (description or "") for c in "<>")
            ),
        }
        notes = []
        if media["duration"] > 60:
            notes.append("Shorts over 60s are supported by YouTube, but <= 60s is recommended for classic Shorts parity.")
        notes.append("Shorts classification is determined by YouTube after upload and cannot be guaranteed locally.")
    elif platform == "TikTok":
        checks = {
            "H.264 or HEVC": media["video"] in {"h264", "hevc"},
            "AAC audio": media["audio"] == "aac",
            "9:16 vertical frame": vertical,
            "3–600 seconds": 3 <= media["duration"] <= 600,
            "File up to 500 MB": 0 < media["size"] <= 500_000_000,
            "Caption <= 2200 chars": len((description or title or "").strip()) <= 2200,
        }
        notes = [
            "Manual export only: TikTok Direct Post excludes private single-owner utilities.",
            "Review TikTok Content Sharing Guidelines for promotional branding restrictions.",
        ]
    elif platform == "X":
        post_text = (description or title or "").strip()
        checks = {
            "H.264 video": media["video"] == "h264",
            "AAC audio": media["audio"] == "aac",
            "Up to 60 fps": 0 < media["fps"] <= 60,
            "Max dimension <= 1920px": max(media["width"], media["height"]) <= 1920,
            "Duration <= 140 seconds": 0 < media["duration"] <= 140,
            "File up to 512 MB": 0 < media["size"] <= 512_000_000,
            "Post text <= 280 chars": len(post_text) <= 280,
        }
        notes = [
            "X API write and video upload require an approved paid tier and cost ceiling.",
        ]
    elif platform == "Threads":
        post_text = (description or title or "").strip()
        checks = {
            "H.264 or HEVC": media["video"] in {"h264", "hevc"},
            "AAC audio": media["audio"] == "aac",
            "Duration <= 300 seconds": 0 < media["duration"] <= 300,
            "File up to 1 GB": 0 < media["size"] <= 1_000_000_000,
            "Post text <= 500 chars": len(post_text) <= 500,
        }
        notes = [
            "Threads video container publishing requires a publicly reachable HTTPS media URL.",
        ]
        if not vertical:
            notes.append("9:16 vertical framing is recommended for mobile feed playback.")
    else:
        raise HTTPException(422, f"Unsupported destination platform: {platform}")

    return {
        "platform": platform,
        "checks": checks,
        "all_passed": all(checks.values()),
        "notes": notes,
        "media": media,
        "dry_run": True,
        "publishing_authorized": False,
    }


def preflight_clip(platform: str, path, *, title: str = "", description: str = "") -> dict:
    media = inspect_media(path)
    result = evaluate_platform(platform, media, title=title, description=description)
    if "all_passed" not in result:
        result["all_passed"] = all(result["checks"].values())
    return result
