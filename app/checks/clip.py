"""CLIP layer of C1: compares what is in a photo. Thresholds E12 and E18."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PIL import Image

Vector = NDArray[np.float32]
Embedder = Callable[[Image.Image], Vector]

CLIP_ALONE_MIN = 0.95
# What a failing embedder raises (model runtime, bad input, memory). C1 then uses pHash only.
EMBED_ERRORS = (RuntimeError, ValueError, OSError, MemoryError)
CLIP_WITH_WEAK_PHASH_MIN = 0.90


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
