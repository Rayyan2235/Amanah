"""CLIP layer of C1: compares what is in a photo. Thresholds E12 and E18."""

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Protocol

import numpy as np
import onnxruntime
from numpy.typing import NDArray
from onnxruntime.capi import onnxruntime_pybind11_state as onnx_errors
from PIL import Image

from app.shared.config import CLIP_MODEL_SHA256
from app.shared.logging import get_logger

Vector = NDArray[np.float32]
Embedder = Callable[[Image.Image], Vector]

CLIP_ALONE_MIN = 0.95
# onnxruntime's own errors (Fail, InvalidArgument and the rest) derive from Exception only.
ONNX_ERRORS: tuple[type[Exception], ...] = tuple(
    error
    for error in vars(onnx_errors).values()
    if isinstance(error, type) and issubclass(error, Exception)
)
# What a failing embedder raises (model runtime, bad input, memory). C1 then uses pHash only.
EMBED_ERRORS = (RuntimeError, ValueError, OSError, MemoryError, *ONNX_ERRORS)
CLIP_WITH_WEAK_PHASH_MIN = 0.90

# Planner A section 5: the ViT-B-32 image tower's input, as open_clip prepares it.
SIDE = 224
MEAN = np.array([0.4815, 0.4578, 0.4082], dtype=np.float32)
STD = np.array([0.2686, 0.2613, 0.2758], dtype=np.float32)

log = get_logger("checks.clip")


@dataclass(frozen=True)
class IndexedVector:
    entry_id: str
    image_ref: str
    vector: Vector


@dataclass(frozen=True)
class ClipPair:
    cosine: float
    item: IndexedVector
    appeal_index: int
    appeal_variant: str


def cosine(a: Vector, b: Vector) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def clip_pairs(
    appeal: Sequence[dict[str, Vector]], registry: Sequence[IndexedVector]
) -> list[ClipPair]:
    return [
        ClipPair(cosine(vector, item.vector), item, i, variant)
        for i, vectors in enumerate(appeal)
        for variant, vector in vectors.items()
        for item in registry
    ]


def best_pair(pairs: Sequence[ClipPair], entry_id: str | None = None) -> ClipPair | None:
    """Highest cosine, ties to the lower entry id; only `entry_id` when given."""
    chosen = [p for p in pairs if entry_id is None or p.item.entry_id == entry_id]
    return min(chosen, key=lambda p: (-p.cosine, p.item.entry_id, p.item.image_ref), default=None)


def pixel_values(img: Image.Image) -> NDArray[np.float32]:
    """Shortest side to 224 (bicubic), centre crop, scale to 0 to 1, normalise, channels first."""
    rgb = img.convert("RGB")
    scale = SIDE / min(rgb.size)
    size = (max(SIDE, round(rgb.width * scale)), max(SIDE, round(rgb.height * scale)))
    resized = rgb.resize(size, Image.Resampling.BICUBIC)
    left, top = (resized.width - SIDE) // 2, (resized.height - SIDE) // 2
    square = resized.crop((left, top, left + SIDE, top + SIDE))
    scaled = (np.asarray(square, dtype=np.float32) / 255 - MEAN) / STD
    return scaled.transpose(2, 0, 1)[np.newaxis].astype(np.float32)


class Session(Protocol):
    def run(
        self, output_names: Sequence[str] | None, input_feed: Mapping[str, NDArray[np.float32]]
    ) -> list[NDArray[np.float32]]: ...


class OnnxEmbedder:
    """The pinned CLIP image tower. onnxruntime sessions are safe to run from several threads."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def __call__(self, img: Image.Image, /) -> Vector:
        (embeds,) = self.session.run(["image_embeds"], {"pixel_values": pixel_values(img)})
        vector: Vector = embeds[0].astype(np.float32)
        norm = float(np.linalg.norm(vector))
        return (vector / norm).astype(np.float32)


@cache
def load_embedder(model_path: Path) -> Embedder | None:
    """The CLIP embedder, or None when the pinned model is not there: C1 then runs pHash only.

    Cached per path, so a missing model is logged once per process (spec test 7).
    """
    if not model_path.is_file():
        log.warning("CLIP model not found at %s; the image check uses pHash only.", model_path)
        return None
    digest = hashlib.sha256()
    with model_path.open("rb") as model:
        for chunk in iter(lambda: model.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != CLIP_MODEL_SHA256:
        log.warning(
            "CLIP model at %s has the wrong SHA-256; the image check uses pHash only.", model_path
        )
        return None
    try:
        session = onnxruntime.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    except EMBED_ERRORS as error:
        log.warning("CLIP model could not load (%s); the image check uses pHash only.", error)
        return None
    return OnnxEmbedder(session)
