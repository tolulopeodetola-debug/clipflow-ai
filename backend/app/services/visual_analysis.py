import argparse
import json
from pathlib import Path

import cv2


BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = (
    BASE_DIR
    / "models"
    / "face_detection"
    / "face_detection_yunet_2023mar.onnx"
)


def analyze_video_faces(
    video_path: str,
    output_path: str,
    sample_interval: float = 1.0,
    model_path: str = str(DEFAULT_MODEL),
    confidence_threshold: float = 0.7,
) -> dict:
    """
    Sample a video at regular intervals and detect faces using YuNet.

    Coordinates are returned in original video pixels and normalized
    coordinates (0 to 1).
    """
    source = Path(video_path)
    model = Path(model_path)

    if not source.exists():
        raise FileNotFoundError(f"Video not found: {source}")

    if not model.exists():
        raise FileNotFoundError(f"YuNet model not found: {model}")

    if sample_interval <= 0:
        raise ValueError("sample_interval must be greater than zero")

    if not 0 < confidence_threshold <= 1:
        raise ValueError("confidence_threshold must be between 0 and 1")

    detector = cv2.FaceDetectorYN.create(
        str(model),
        "",
        (320, 320),
        confidence_threshold,
        0.3,
        5000,
    )

    if detector is None:
        raise RuntimeError("Could not initialize YuNet face detector")

    capture = cv2.VideoCapture(str(source))

    if not capture.isOpened():
        raise RuntimeError(f"Could not open video: {source}")

    fps = capture.get(cv2.CAP_PROP_FPS)
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    original_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    original_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))

    if fps <= 0 or original_width <= 0 or original_height <= 0:
        capture.release()
        raise RuntimeError("Could not read valid video metadata")

    duration = total_frames / fps
    frame_interval = max(1, round(fps * sample_interval))

    analysis_frames = []
    frame_index = 0
    sampled_frames = 0
    frames_with_faces = 0
    total_faces = 0

    try:
        while True:
            success, frame = capture.read()

            if not success:
                break

            if frame_index % frame_interval == 0:
                sampled_frames += 1

                # Resize large frames to speed up face detection.
                detection_width = min(640, original_width)
                scale = detection_width / original_width
                detection_height = round(original_height * scale)

                resized = cv2.resize(
                    frame,
                    (detection_width, detection_height),
                )

                # YuNet requires the detector input size to match the image.
                detector.setInputSize(
                    (detection_width, detection_height)
                )

                _, detected_faces = detector.detect(resized)

                faces = []

                if detected_faces is not None:
                    for detection in detected_faces:
                        x, y, width, height = detection[:4]
                        confidence = float(detection[14])

                        # Convert bounding box coordinates to original pixels.
                        x_original = round(float(x) / scale)
                        y_original = round(float(y) / scale)
                        width_original = round(float(width) / scale)
                        height_original = round(float(height) / scale)

                        # YuNet returns five facial landmarks.
                        landmarks = detection[4:14].reshape(5, 2)

                        original_landmarks = [
                            {
                                "x": round(float(point[0]) / scale, 2),
                                "y": round(float(point[1]) / scale, 2),
                            }
                            for point in landmarks
                        ]

                        faces.append({
                            "x": x_original,
                            "y": y_original,
                            "width": width_original,
                            "height": height_original,
                            "confidence": round(confidence, 4),
                            "normalized": {
                                "x": round(x_original / original_width, 5),
                                "y": round(y_original / original_height, 5),
                                "width": round(width_original / original_width, 5),
                                "height": round(height_original / original_height, 5),
                            },
                            "landmarks": original_landmarks,
                        })

                if faces:
                    frames_with_faces += 1
                    total_faces += len(faces)

                analysis_frames.append({
                    "timestamp_seconds": round(frame_index / fps, 3),
                    "face_count": len(faces),
                    "faces": faces,
                })

            frame_index += 1

    finally:
        capture.release()

    result = {
        "video": str(source),
        "model": str(model),
        "detector": "YuNet",
        "duration_seconds": round(duration, 3),
        "fps": round(fps, 3),
        "frame_width": original_width,
        "frame_height": original_height,
        "sample_interval_seconds": sample_interval,
        "confidence_threshold": confidence_threshold,
        "sampled_frames": sampled_frames,
        "frames_with_faces": frames_with_faces,
        "total_faces_detected": total_faces,
        "face_detection_rate": (
            round(frames_with_faces / sampled_frames, 4)
            if sampled_frames
            else 0
        ),
        "frames": analysis_frames,
    }

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    destination.write_text(
        json.dumps(result, indent=2),
        encoding="utf-8",
    )

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Detect faces in a video using YuNet."
    )

    parser.add_argument("--video", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--model", default=str(DEFAULT_MODEL))
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--confidence", type=float, default=0.7)

    args = parser.parse_args()

    analysis = analyze_video_faces(
        video_path=args.video,
        output_path=args.output,
        sample_interval=args.interval,
        model_path=args.model,
        confidence_threshold=args.confidence,
    )

    print("\nFace analysis completed")
    print(f"Detector: {analysis['detector']}")
    print(f"Duration: {analysis['duration_seconds']} seconds")
    print(f"Frames sampled: {analysis['sampled_frames']}")
    print(f"Frames containing faces: {analysis['frames_with_faces']}")
    print(f"Total faces detected: {analysis['total_faces_detected']}")
    print(f"Detection rate: {analysis['face_detection_rate']:.1%}")
    print(f"Results saved to: {args.output}")
