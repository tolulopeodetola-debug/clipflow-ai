import subprocess
import uuid
from pathlib import Path

from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[2]
UPLOAD_DIR = BACKEND_DIR / "storage" / "uploads"
AUDIO_DIR = BACKEND_DIR / "storage" / "audio"

AUDIO_DIR.mkdir(parents=True, exist_ok=True)


def extract_audio(video_id: str):
    # Validate the ID before using it to locate a file.
    try:
        video_uuid = uuid.UUID(video_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid video ID.")

    video_id = str(video_uuid)

    matches = list(UPLOAD_DIR.glob(f"{video_id}.*"))

    if not matches:
        raise HTTPException(status_code=404, detail="Uploaded video not found.")

    video_path = matches[0]
    audio_path = AUDIO_DIR / f"{video_id}.wav"

    command = [
        "ffmpeg",
        "-y",
        "-i", str(video_path),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-c:a", "pcm_s16le",
        str(audio_path),
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=1800,
        )

        if result.returncode != 0:
            audio_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=422,
                detail=f"FFmpeg could not extract audio: {result.stderr[-1500:]}",
            )

        duration_result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )

        duration_seconds = float(duration_result.stdout.strip())

        return {
            "video_id": video_id,
            "audio_filename": audio_path.name,
            "audio_path": str(audio_path),
            "audio_size_bytes": audio_path.stat().st_size,
            "duration_seconds": round(duration_seconds, 2),
            "format": "wav",
            "sample_rate": 16000,
            "channels": 1,
            "status": "audio_extracted",
        }

    except subprocess.TimeoutExpired:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=408,
            detail="Audio extraction timed out.",
        )
    except subprocess.CalledProcessError as exc:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=422,
            detail=f"Could not read extracted audio: {exc}",
        )
