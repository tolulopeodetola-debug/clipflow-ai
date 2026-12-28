import json
from threading import Lock
import os
import uuid
from pathlib import Path

import soundfile as sf
from fastapi import HTTPException
from faster_whisper import WhisperModel

BACKEND_DIR = Path(__file__).resolve().parents[2]
AUDIO_DIR = BACKEND_DIR / "storage" / "audio"
TRANSCRIPT_DIR = BACKEND_DIR / "storage" / "transcripts"

TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)

SAMPLE_RATE = 16000

_model = None


_model_lock = Lock()


def get_model():
    with _model_lock:
        return _load_model()


def _load_model():
    global _model

    if _model is None:
        _model = WhisperModel(
            "small",
            device="cpu",
            compute_type="int8",
        )

    return _model


def _transcribe_with_openai(audio_path: Path, language: str | None):
    """Optional API transcription path (CLIPFLOW_TRANSCRIPTION_PROVIDER=openai)."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="OPENAI_API_KEY is required when CLIPFLOW_TRANSCRIPTION_PROVIDER=openai.",
        )
    from openai import OpenAI

    model_name = os.getenv("CLIPFLOW_OPENAI_TRANSCRIPTION_MODEL", "whisper-1").strip() or "whisper-1"
    client = OpenAI(api_key=api_key)
    with audio_path.open("rb") as fh:
        kwargs = {
            "model": model_name,
            "file": fh,
            "response_format": "verbose_json",
            "timestamp_granularities": ["word", "segment"],
        }
        if language:
            kwargs["language"] = language
        response = client.audio.transcriptions.create(**kwargs)

    raw_words = getattr(response, "words", None) or []
    raw_segments = getattr(response, "segments", None) or []
    all_words = []
    for w in raw_words:
        text = str(getattr(w, "word", "") if not isinstance(w, dict) else w.get("word", "")).strip()
        start = float(getattr(w, "start", 0.0) if not isinstance(w, dict) else w.get("start", 0.0))
        end = float(getattr(w, "end", start) if not isinstance(w, dict) else w.get("end", start))
        if text:
            all_words.append({"start": round(start, 3), "end": round(end, 3), "text": text})

    transcript_segments = []
    for seg in raw_segments:
        s_start = float(getattr(seg, "start", 0.0) if not isinstance(seg, dict) else seg.get("start", 0.0))
        s_end = float(getattr(seg, "end", s_start) if not isinstance(seg, dict) else seg.get("end", s_start))
        s_text = str(getattr(seg, "text", "") if not isinstance(seg, dict) else seg.get("text", "")).strip()
        seg_words = [w for w in all_words if s_start - 0.05 <= w["start"] <= s_end + 0.05]
        transcript_segments.append({
            "start": round(s_start, 3),
            "end": round(s_end, 3),
            "text": s_text,
            "words": seg_words,
        })

    detected_lang = getattr(response, "language", None) or language or "unknown"
    return transcript_segments, all_words, detected_lang, None


def transcribe_audio(video_id: str, language: str | None = None):
    try:
        video_id = str(uuid.UUID(video_id))
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    audio_path = AUDIO_DIR / f"{video_id}.wav"

    if not audio_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Extracted audio not found. Extract audio first.",
        )

    try:
        audio_info = sf.info(str(audio_path))

        if audio_info.samplerate != SAMPLE_RATE:
            raise HTTPException(
                status_code=422,
                detail=f"Expected {SAMPLE_RATE} Hz audio, got {audio_info.samplerate} Hz.",
            )

        duration_seconds = audio_info.duration

        provider = os.getenv("CLIPFLOW_TRANSCRIPTION_PROVIDER", "local").strip().lower()
        if provider == "openai":
            transcript_segments, all_words, detected_language, lang_prob = _transcribe_with_openai(
                audio_path, language
            )
            info = type("_Info", (), {"language": detected_language, "language_probability": lang_prob or 1.0})()
        else:
            model = get_model()

            segments, info = model.transcribe(
                str(audio_path),
                language=language,
                beam_size=5,
                vad_filter=True,
                condition_on_previous_text=True,
                word_timestamps=True,
            )

            transcript_segments = []
            all_words = []

            for segment in segments:
                segment_words = []

                for word in segment.words or []:
                    word_data = {
                        "start": round(word.start, 3),
                        "end": round(word.end, 3),
                        "text": word.word.strip(),
                    }

                    probability = getattr(word, "probability", None)
                    if isinstance(probability, (int, float)) and 0 <= probability <= 1:
                        word_data["probability"] = round(probability, 4)
                    segment_words.append(word_data)
                    all_words.append(word_data)

                transcript_segments.append({
                    "start": round(segment.start, 3),
                    "end": round(segment.end, 3),
                    "text": segment.text.strip(),
                    "words": segment_words,
                })

        if not transcript_segments:
            raise HTTPException(
                status_code=422,
                detail="No speech segments were detected in the audio.",
            )

        full_text = " ".join(
            segment["text"]
            for segment in transcript_segments
        )

        clean_segments = [
            {
                "start": segment["start"],
                "end": segment["end"],
                "text": segment["text"],
            }
            for segment in transcript_segments
        ]

        speech_end_seconds = max(
            segment["end"]
            for segment in transcript_segments
        )

        result = {
            "video_id": video_id,
            "language": info.language,
            "language_probability": round(
                info.language_probability, 4
            ),
            "duration_seconds": round(duration_seconds, 2),
            "speech_end_seconds": round(speech_end_seconds, 2),
            "chunks_processed": None,
            "full_text": full_text,
            "words": all_words,
            "segments": transcript_segments,
            "clean_segments": clean_segments,
            "chunk_diagnostics": [],
            "last_segment_end": round(speech_end_seconds, 2),
            "status": "transcribed",
        }

        transcript_path = (
            TRANSCRIPT_DIR / f"{video_id}.json"
        )

        with transcript_path.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                result,
                file,
                indent=2,
                ensure_ascii=False,
            )

        return result

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Transcription failed: {str(exc)}",
        )
