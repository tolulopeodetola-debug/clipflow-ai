"""Offline checks for the documented Meta Reels upload profiles."""
from fractions import Fraction
import json
import math
import subprocess

from fastapi import HTTPException


def inspect(path):
    try:
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-format_whitelist", "mov", "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,bit_rate,sample_rate,sample_aspect_ratio:format=duration,size,format_name",
            "-of", "json", str(path),
        ], check=True, timeout=15, capture_output=True)
        payload = json.loads(probe.stdout)
        streams = payload["streams"]
        video, = [s for s in streams if s["codec_type"] == "video"]
        audio, = [s for s in streams if s["codec_type"] == "audio"]
        fmt = payload["format"]
        duration = float(fmt["duration"])
        rate = Fraction(video["avg_frame_rate"])
        if (not math.isfinite(duration) or duration <= 0 or rate <= 0
                or int(fmt["size"]) != path.stat().st_size):
            raise ValueError
        return dict(duration=duration, size=int(fmt["size"]), width=int(video["width"]),
                    height=int(video["height"]), fps=float(rate), video=video["codec_name"],
                    audio=audio["codec_name"], sample_rate=int(audio["sample_rate"]),
                    square_pixels=video.get("sample_aspect_ratio") == "1:1",
                    video_bps=int(video.get("bit_rate") or 0), audio_bps=int(audio.get("bit_rate") or 0))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError, ZeroDivisionError):
        raise HTTPException(422,"Unable to verify a single video and audio stream in this clip.") from None


def evaluate(platform, media):
    if platform not in {"Instagram Reels","Facebook Reels"}:
        raise HTTPException(422,"Choose an Instagram or Facebook Reels plan.")
    vertical = media["square_pixels"] and media["width"] * 16 == media["height"] * 9
    if platform == "Instagram Reels":
        checks = {
            "H.264 or HEVC":media["video"] in {"h264","hevc"},
            "AAC at 48 kHz":media["audio"] == "aac" and media["sample_rate"] == 48000,
            "23–60 fps":23 <= media["fps"] <= 60,
            "Width up to 1920 pixels":0 < media["width"] <= 1920,
            "Video bitrate up to 25 Mbps":0 < media["video_bps"] <= 25000000,
            "3–900 seconds":3 <= media["duration"] <= 900,
            "File up to 1 GB":0 < media["size"] <= 1000000000,
        }
        notes = [] if vertical else ["9:16 is recommended"]
        if media["audio_bps"] != 128000:
            notes.append("Check the 128 kbps audio target")
    else:
        checks = {
            "At least 540 × 960":media["width"] >= 540 and media["height"] >= 960,
            "9:16 square pixels":vertical,
            "At least 23 fps":media["fps"] >= 23,
            "4–60 seconds":4 <= media["duration"] <= 60,
        }
        notes = []
    return dict(platform=platform, checks=checks, notes=notes, media=media,
                dry_run=True, publishing_authorized=False)
