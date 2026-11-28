import hashlib
import os
import urllib.request
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from .contracts import FaceDetectionUnavailable
from .opencv import opencv

# YuNet face detector from the OpenCV Model Zoo (MIT License; see THIRD_PARTY_NOTICES.md). It is downloaded once into
# an ignored model cache and pinned by digest, never committed.
YUNET_MODEL_ID: Final = "face_detection_yunet_2023mar"
YUNET_URL: Final = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
YUNET_SHA256: Final = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
MODEL_ROOT_ENVIRONMENT: Final = "CLIPFARM_MODEL_ROOT"
DOWNLOAD_TIMEOUT_SECONDS = 60


def _model_path() -> Path:
    root = Path(os.environ.get(MODEL_ROOT_ENVIRONMENT, Path.home() / ".clipfarm" / "models"))
    return root / f"{YUNET_MODEL_ID}.onnx"


def _digest(path: Path) -> str:
    with path.open("rb") as model:
        return hashlib.file_digest(model, "sha256").hexdigest()


def ensure_yunet_model() -> Path:
    """The pinned model file, downloading it on first use. A missing or altered model makes the detector unavailable,
    which falls back to the blur layout instead of failing the job."""
    path = _model_path()
    if path.is_file() and _digest(path) == YUNET_SHA256:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(YUNET_URL, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            partial.write_bytes(response.read())
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise FaceDetectionUnavailable("YuNet model could not be downloaded") from error
    if _digest(partial) != YUNET_SHA256:
        partial.unlink(missing_ok=True)
        raise FaceDetectionUnavailable("YuNet model download did not match its pinned digest")
    partial.replace(path)
    return path


class YuNetFaces:
    """Faces in BGR frames as (x, y, width, height) in the frame's own pixels."""

    def __init__(self, score_threshold: float = 0.7, nms_threshold: float = 0.3) -> None:
        cv2 = opencv()

        self._detector = cv2.FaceDetectorYN.create(
            str(ensure_yunet_model()), "", (320, 320), score_threshold, nms_threshold, 5000
        )

    def detect(self, frame: NDArray[np.uint8]) -> list[tuple[float, float, float, float]]:
        height, width = frame.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(frame)
        if faces is None:
            return []
        return [(float(row[0]), float(row[1]), float(row[2]), float(row[3])) for row in faces]
