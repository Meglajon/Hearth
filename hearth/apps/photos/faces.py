"""Finding faces in photos and describing each one as numbers that can be compared.
No Qt here.

Uses two small models that ship with Hearth (in the models folder) and run on OpenCV:
  * YuNet finds faces and their eyes, nose and mouth corners.
  * SFace turns each face into 128 numbers (an "embedding"). Two photos of the same
    person give embeddings pointing the same way, so comparing them says how alike two
    faces are (see people.py).
Everything runs on this computer; nothing is uploaded.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

from PIL import Image

try:
    import numpy as np
except ImportError:     # it comes with OpenCV; until then missing_reason() says what to do
    np = None

from . import imaging

log = logging.getLogger("hearth.photos")

MODEL_DIR = Path(__file__).with_name("models")
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNISER_FILE = "face_recognition_sface_2021dec.onnx"

DETECT_EDGE = 1280        # long edge photos are read at to look for faces, in pixels
MIN_FACE_PIXELS = 24      # smaller faces (at that size) are too blurry to recognise
MIN_SCORE = 0.8           # how sure the finder must be that it's a face (0-1)
CROP_QUALITY = 82         # JPEG quality of the face pictures shown in the People window
EMBEDDING_SIZE = 128


class FacesUnavailable(Exception):
    """Face finding can't run here; the message is worded for the user."""


@dataclass
class FoundFace:
    """One face in a photo."""

    box: Tuple[float, float, float, float]   # left, top, width, height as fractions (0-1)
    score: float                             # how sure the finder is that it's a face
    embedding: bytes                         # 128 float32s, length 1
    crop: bytes                              # small upright JPEG of the face


NEEDS_INSTALL = ("Finding people needs an extra part (OpenCV) that isn't installed yet. "
                 "Close Hearth, double-click Install Hearth.bat (it's safe to run again), "
                 "then open Hearth again.")
MODELS_MISSING = ("The face-finding files are missing from Hearth's folder. Get a complete "
                  "copy of Hearth again, then run Install Hearth.bat.")


def missing_reason(model_dir: Path = MODEL_DIR) -> str:
    """Why faces can't be found on this computer, in the user's words; "" when they can."""
    try:
        import cv2  # noqa: F401
    except ImportError:
        return NEEDS_INSTALL
    if not (model_dir / DETECTOR_FILE).is_file() or not (model_dir / RECOGNISER_FILE).is_file():
        return MODELS_MISSING
    return ""


def to_vector(embedding: bytes) -> np.ndarray:
    """An embedding as saved, back to an array of 128 numbers."""
    return np.frombuffer(embedding, dtype=np.float32)


def to_bytes(vector: np.ndarray) -> bytes:
    """An embedding array made length 1 and packed for saving."""
    vector = np.asarray(vector, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(vector))
    return (vector / norm if norm else vector).astype(np.float32).tobytes()


class FaceFinder:
    """Finds faces in pictures. Not thread-safe: make one per worker thread."""

    def __init__(self, model_dir: Path = MODEL_DIR):
        reason = missing_reason(model_dir)
        if reason:
            raise FacesUnavailable(reason)
        import cv2
        detector, recogniser = model_dir / DETECTOR_FILE, model_dir / RECOGNISER_FILE
        _quieten(cv2)
        self._cv2 = cv2
        self._detector = cv2.FaceDetectorYN.create(str(detector), "", (320, 320), MIN_SCORE,
                                                   0.3, 5000)
        self._recogniser = cv2.FaceRecognizerSF.create(str(recogniser), "")

    def find_in_file(self, path: str) -> List[FoundFace]:
        """Faces in a photo file (read the right way up, at DETECT_EDGE)."""
        return self.find_in_image(imaging.load_scaled(path, DETECT_EDGE))

    def find_in_image(self, picture: Image.Image) -> List[FoundFace]:
        """Faces in a picture, biggest first."""
        bgr = np.ascontiguousarray(np.asarray(picture.convert("RGB"))[:, :, ::-1])
        height, width = bgr.shape[:2]
        self._detector.setInputSize((width, height))
        _count, rows = self._detector.detect(bgr)
        if rows is None:
            return []
        found: List[FoundFace] = []
        for row in rows:
            x, y, w, h = (float(v) for v in row[:4])
            if min(w, h) < MIN_FACE_PIXELS:
                continue
            aligned = self._recogniser.alignCrop(bgr, row)
            vector = self._recogniser.feature(aligned)
            box = (max(0.0, x / width), max(0.0, y / height), w / width, h / height)
            found.append(FoundFace(box=box, score=float(row[-1]), embedding=to_bytes(vector),
                                   crop=_jpeg(aligned)))
        found.sort(key=lambda f: -(f.box[2] * f.box[3]))
        return found


def _jpeg(bgr: np.ndarray) -> bytes:
    picture = Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1]))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=CROP_QUALITY)
    return out.getvalue()


def _quieten(cv2) -> None:
    """OpenCV prints warnings to the console about its own internals; they mean nothing
    to anyone using Hearth."""
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    except AttributeError:
        pass


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """How alike two faces are: about 1 for the same photo, above SAME_PERSON (people.py)
    for the same person, near 0 for strangers."""
    return float(np.dot(a, b))
