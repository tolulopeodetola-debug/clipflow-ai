
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[2]

DEFAULT_FFMPEG = "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"

EXPECTED_WIDTH = 720
EXPECTED_HEIGHT = 1280
EXPECTED_VIDEO_CODEC = "h264"
EXPECTED_AUDIO_CODEC = "aac"

MIN_CLIP_DURATION = 10.0
MAX_CLIP_DURATION = 180.0

MAX_AV_SYNC_DIFFERENCE = 0.25
MAX_BLACK_DURATION = 2.0
MAX_FREEZE_DURATION = 3.0
MAX_SILENCE_DURATION = 5.0

ANALYSIS_TIMEOUT = 300


def get_binary(name):
    """
    Resolve FFmpeg or FFprobe executable paths.
    """
    env_name = f"{name.upper()}_BINARY"
    configured = os.getenv(env_name)

    if configured:
        return configured

    if name == "ffmpeg":
        if Path(DEFAULT_FFMPEG).exists():
            return DEFAULT_FFMPEG

    return shutil.which(name)


def run_command(command, timeout=ANALYSIS_TIMEOUT):
    """
    Execute an external media-analysis command.
    """
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"Command timed out after {timeout} seconds."
        )

    except FileNotFoundError:
        raise RuntimeError(
            f"Executable not found: {command[0]}"
        )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr[-3000:]
        )

    return result


def make_check(name, passed, severity, message, details=None):
    """
    Standardize individual QC check results.
    """
    return {
        "name": name,
        "passed": bool(passed),
        "severity": severity,
        "message": message,
        "details": details or {},
    }


def inspect_media_file(video_path):
    """
    Inspect media streams and container metadata using FFprobe.
    """
    ffprobe = get_binary("ffprobe")

    if not ffprobe:
        raise RuntimeError("FFprobe executable was not found.")

    command = [
        ffprobe,
        "-v", "error",
        "-show_streams",
        "-show_format",
        "-of", "json",
        str(video_path),
    ]

    result = run_command(command)
    data = json.loads(result.stdout)

    return data


def get_stream_duration(stream, format_data):
    """
    Get stream duration, falling back to container duration.
    """
    duration = stream.get("duration")

    if duration is not None:
        return float(duration)

    duration = format_data.get("duration")

    if duration is not None:
        return float(duration)

    return None


def check_file(video_path):
    """
    Check that the rendered video exists and is non-empty.
    """
    exists = video_path.exists()

    if not exists:
        return make_check(
            "file_exists",
            False,
            "error",
            "Rendered video file does not exist.",
        )

    size = video_path.stat().st_size

    return make_check(
        "file_integrity",
        size > 0,
        "error",
        (
            "Rendered video file exists and is non-empty."
            if size > 0
            else "Rendered video file is empty."
        ),
        {
            "file_size_bytes": size,
        },
    )


def check_streams(data):
    """
    Validate video and audio streams.
    """
    checks = []

    streams = data.get("streams", [])
    format_data = data.get("format", {})

    video_streams = [
        stream for stream in streams
        if stream.get("codec_type") == "video"
    ]

    audio_streams = [
        stream for stream in streams
        if stream.get("codec_type") == "audio"
    ]

    if not video_streams:
        checks.append(
            make_check(
                "video_stream",
                False,
                "error",
                "No video stream found.",
            )
        )

        return checks, None, None

    video = video_streams[0]

    width = video.get("width")
    height = video.get("height")
    codec = video.get("codec_name")

    resolution_ok = (
        width == EXPECTED_WIDTH
        and height == EXPECTED_HEIGHT
    )

    checks.append(
        make_check(
            "video_resolution",
            resolution_ok,
            "error",
            (
                "Video resolution is correct."
                if resolution_ok
                else "Unexpected video resolution."
            ),
            {
                "actual": f"{width}x{height}",
                "expected": (
                    f"{EXPECTED_WIDTH}x{EXPECTED_HEIGHT}"
                ),
            },
        )
    )

    codec_ok = codec == EXPECTED_VIDEO_CODEC

    checks.append(
        make_check(
            "video_codec",
            codec_ok,
            "error",
            (
                "Video codec is correct."
                if codec_ok
                else "Unexpected video codec."
            ),
            {
                "actual": codec,
                "expected": EXPECTED_VIDEO_CODEC,
            },
        )
    )

    video_duration = get_stream_duration(
        video,
        format_data,
    )

    duration_ok = (
        video_duration is not None
        and MIN_CLIP_DURATION <= video_duration <= MAX_CLIP_DURATION
    )

    checks.append(
        make_check(
            "video_duration",
            duration_ok,
            "error",
            (
                "Video duration is within the allowed range."
                if duration_ok
                else "Video duration is outside the allowed range."
            ),
            {
                "actual_seconds": video_duration,
                "minimum_seconds": MIN_CLIP_DURATION,
                "maximum_seconds": MAX_CLIP_DURATION,
            },
        )
    )

    if not audio_streams:
        checks.append(
            make_check(
                "audio_stream",
                False,
                "error",
                "No audio stream found.",
            )
        )

        return checks, video_duration, None

    audio = audio_streams[0]
    audio_codec = audio.get("codec_name")

    audio_codec_ok = audio_codec == EXPECTED_AUDIO_CODEC

    checks.append(
        make_check(
            "audio_codec",
            audio_codec_ok,
            "error",
            (
                "Audio codec is correct."
                if audio_codec_ok
                else "Unexpected audio codec."
            ),
            {
                "actual": audio_codec,
                "expected": EXPECTED_AUDIO_CODEC,
            },
        )
    )

    audio_duration = get_stream_duration(
        audio,
        format_data,
    )

    checks.append(
        make_check(
            "audio_duration",
            audio_duration is not None and audio_duration > 0,
            "error",
            (
                "Audio duration is valid."
                if audio_duration is not None and audio_duration > 0
                else "Audio duration is missing or invalid."
            ),
            {
                "actual_seconds": audio_duration,
            },
        )
    )

    if video_duration is not None and audio_duration is not None:
        difference = abs(video_duration - audio_duration)

        sync_ok = difference <= MAX_AV_SYNC_DIFFERENCE

        checks.append(
            make_check(
                "audio_video_duration_sync",
                sync_ok,
                "warning",
                (
                    "Audio and video durations are aligned."
                    if sync_ok
                    else "Audio and video duration difference is high."
                ),
                {
                    "difference_seconds": round(difference, 4),
                    "maximum_difference_seconds": (
                        MAX_AV_SYNC_DIFFERENCE
                    ),
                },
            )
        )

    return checks, video_duration, audio_duration


def parse_detection_events(stderr, pattern):
    """
    Extract start and end timestamps from FFmpeg detection logs.
    """
    events = []

    for match in re.finditer(pattern, stderr):
        values = match.groupdict()

        try:
            start = float(values["start"])
            end = float(values["end"])
        except (KeyError, TypeError, ValueError):
            continue

        if end >= start:
            events.append({
                "start": start,
                "end": end,
                "duration": end - start,
            })

    return events


def analyze_visual_anomalies(video_path):
    """
    Detect long black sections and frozen frames.
    """
    ffmpeg = get_binary("ffmpeg")

    if not ffmpeg:
        raise RuntimeError("FFmpeg executable was not found.")

    command = [
        ffmpeg,
        "-hide_banner",
        "-i", str(video_path),
        "-vf",
        (
            "blackdetect=d=0.1:pix_th=0.10,"
            "freezedetect=n=-50dB:d=0.5"
        ),
        "-an",
        "-f", "null",
        "-",
    ]

    # Detection filters report events through stderr.
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=ANALYSIS_TIMEOUT,
        )

    except subprocess.TimeoutExpired:
        raise RuntimeError("Visual analysis timed out.")

    except FileNotFoundError:
        raise RuntimeError("FFmpeg executable was not found.")

    stderr = result.stderr

    black_events = parse_detection_events(
        stderr,
        r"black_start:(?P<start>[\d.]+)\s+"
        r"black_end:(?P<end>[\d.]+)",
    )

    freeze_events = parse_detection_events(
        stderr,
        r"freeze_start:\s*(?P<start>[\d.]+)\s+"
        r"freeze_end:\s*(?P<end>[\d.]+)",
    )

    longest_black = max(
        (event["duration"] for event in black_events),
        default=0,
    )

    longest_freeze = max(
        (event["duration"] for event in freeze_events),
        default=0,
    )

    return {
        "black_events": black_events,
        "freeze_events": freeze_events,
        "longest_black_seconds": round(longest_black, 3),
        "longest_freeze_seconds": round(longest_freeze, 3),
    }


def analyze_audio_silence(video_path):
    """
    Detect unusually long silent sections.
    """
    ffmpeg = get_binary("ffmpeg")

    if not ffmpeg:
        raise RuntimeError("FFmpeg executable was not found.")

    command = [
        ffmpeg,
        "-hide_banner",
        "-i", str(video_path),
        "-af", "silencedetect=noise=-45dB:d=0.5",
        "-vn",
        "-f", "null",
        "-",
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=ANALYSIS_TIMEOUT,
        )

    except subprocess.TimeoutExpired:
        raise RuntimeError("Audio analysis timed out.")

    except FileNotFoundError:
        raise RuntimeError("FFmpeg executable was not found.")

    stderr = result.stderr

    events = []

    starts = re.findall(
        r"silence_start:\s*([\d.]+)",
        stderr,
    )

    ends = re.findall(
        r"silence_end:\s*([\d.]+)",
        stderr,
    )

    for index, start in enumerate(starts):
        start_value = float(start)

        if index < len(ends):
            end_value = float(ends[index])
        else:
            continue

        if end_value >= start_value:
            events.append({
                "start": start_value,
                "end": end_value,
                "duration": end_value - start_value,
            })

    longest_silence = max(
        (event["duration"] for event in events),
        default=0,
    )

    return {
        "silence_events": events,
        "longest_silence_seconds": round(
            longest_silence,
            3,
        ),
    }


def analyze_captions(caption_path, video_duration):
    """
    Validate generated ASS caption events and their timestamps.
    """
    caption_path = Path(caption_path)

    if not caption_path.exists():
        return [
            make_check(
                "caption_file",
                False,
                "error",
                "Caption file does not exist.",
            )
        ]

    content = caption_path.read_text(encoding="utf-8")

    events = re.findall(
        r"^Dialogue:\s*\d+,"
        r"([^,]+),([^,]+),[^,]*,"
        r"[^,]*,[^,]*,[^,]*,[^,]*,"
        r"[^,]*,(.*)$",
        content,
        flags=re.MULTILINE,
    )

    checks = []

    checks.append(
        make_check(
            "caption_file",
            True,
            "error",
            "Caption file exists.",
            {
                "path": str(caption_path),
            },
        )
    )

    if not events:
        checks.append(
            make_check(
                "caption_events",
                False,
                "error",
                "No caption dialogue events found.",
            )
        )

        return checks

    def parse_ass_timestamp(value):
        hours, minutes, seconds = value.split(":")
        return (
            int(hours) * 3600
            + int(minutes) * 60
            + float(seconds)
        )

    invalid_events = []
    outside_events = []
    empty_events = []
    previous_start = -1

    for index, (start_text, end_text, caption_text) in enumerate(events):
        try:
            start = parse_ass_timestamp(start_text)
            end = parse_ass_timestamp(end_text)
        except (ValueError, TypeError):
            invalid_events.append(index)
            continue

        if end <= start or start < 0:
            invalid_events.append(index)
            continue

        if start < previous_start:
            invalid_events.append(index)

        previous_start = start

        if video_duration is not None and end > video_duration + 0.1:
            outside_events.append(index)

        if not caption_text.strip():
            empty_events.append(index)

    checks.append(
        make_check(
            "caption_events",
            len(events) > 0,
            "error",
            f"Found {len(events)} caption events.",
            {
                "event_count": len(events),
            },
        )
    )

    checks.append(
        make_check(
            "caption_timestamps",
            not invalid_events and not outside_events,
            "error",
            (
                "Caption timestamps are valid."
                if not invalid_events and not outside_events
                else "Invalid or out-of-range caption timestamps found."
            ),
            {
                "invalid_event_indices": invalid_events,
                "out_of_range_event_indices": outside_events,
            },
        )
    )

    checks.append(
        make_check(
            "caption_text",
            not empty_events,
            "error",
            (
                "All caption events contain text."
                if not empty_events
                else "Empty caption events were found."
            ),
            {
                "empty_event_indices": empty_events,
            },
        )
    )

    return checks


def determine_status(checks):
    """
    Determine overall QC status from individual checks.
    """
    if any(
        not check["passed"] and check["severity"] == "error"
        for check in checks
    ):
        return "failed"

    if any(
        not check["passed"] and check["severity"] == "warning"
        for check in checks
    ):
        return "passed_with_warnings"

    return "passed"


def run_quality_control(video_path, caption_path=None):
    """
    Run the complete first-version QC pipeline.
    """
    video_path = Path(video_path)

    checks = []
    report = {
        "video_path": str(video_path),
        "status": "failed",
        "summary": {},
        "checks": checks,
        "visual_analysis": {},
        "audio_analysis": {},
    }

    file_check = check_file(video_path)
    checks.append(file_check)

    if not file_check["passed"]:
        report["summary"] = {
            "total_checks": len(checks),
            "passed_checks": 0,
            "failed_checks": 1,
            "warning_checks": 0,
        }

        return report

    try:
        media_data = inspect_media_file(video_path)

        stream_checks, video_duration, audio_duration = (
            check_streams(media_data)
        )

        checks.extend(stream_checks)

        report["media"] = {
            "duration_seconds": video_duration,
            "audio_duration_seconds": audio_duration,
            "file_size_bytes": video_path.stat().st_size,
        }

    except Exception as exc:
        checks.append(
            make_check(
                "media_inspection",
                False,
                "error",
                str(exc),
            )
        )

        report["status"] = "failed"
        return report

    try:
        visual = analyze_visual_anomalies(video_path)

        report["visual_analysis"] = visual

        black_ok = (
            visual["longest_black_seconds"] <= MAX_BLACK_DURATION
        )

        freeze_ok = (
            visual["longest_freeze_seconds"] <= MAX_FREEZE_DURATION
        )

        checks.append(
            make_check(
                "black_frames",
                black_ok,
                "warning",
                (
                    "No unusually long black sections detected."
                    if black_ok
                    else "An unusually long black section was detected."
                ),
                visual,
            )
        )

        checks.append(
            make_check(
                "frozen_frames",
                freeze_ok,
                "warning",
                (
                    "No unusually long frozen sections detected."
                    if freeze_ok
                    else "An unusually long frozen section was detected."
                ),
                visual,
            )
        )

    except Exception as exc:
        checks.append(
            make_check(
                "visual_analysis",
                False,
                "warning",
                str(exc),
            )
        )

    if audio_duration is not None:
        try:
            audio = analyze_audio_silence(video_path)

            report["audio_analysis"] = audio

            silence_ok = (
                audio["longest_silence_seconds"]
                <= MAX_SILENCE_DURATION
            )

            checks.append(
                make_check(
                    "audio_silence",
                    silence_ok,
                    "warning",
                    (
                        "No unusually long silence detected."
                        if silence_ok
                        else "An unusually long silent section was detected."
                    ),
                    audio,
                )
            )

        except Exception as exc:
            checks.append(
                make_check(
                    "audio_analysis",
                    False,
                    "warning",
                    str(exc),
                )
            )

    if caption_path is not None:
        checks.extend(
            analyze_captions(
                caption_path=caption_path,
                video_duration=video_duration,
            )
        )

    report["status"] = determine_status(checks)

    passed = sum(
        1 for check in checks if check["passed"]
    )

    failed = sum(
        1 for check in checks
        if not check["passed"] and check["severity"] == "error"
    )

    warnings = sum(
        1 for check in checks
        if not check["passed"] and check["severity"] == "warning"
    )

    report["summary"] = {
        "total_checks": len(checks),
        "passed_checks": passed,
        "failed_checks": failed,
        "warning_checks": warnings,
    }

    return report
