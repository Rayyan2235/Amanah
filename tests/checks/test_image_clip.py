"""E12 and E18 rules for CLIP, with a fake embedder. Real model tests join with the model (T1.4)."""

import math
from pathlib import Path

import imagehash
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.checks.clip import IndexedVector, Vector
from app.checks.image import (
    ImageIndex,
    IndexedHash,
    build_image_index,
    check_image,
    hash_appeal_image,
)
from app.checks.signals import Outcome
from app.extract.schema import Extracted
from app.registry.models import RegistryEntry

APPEAL = np.array([1.0, 0.0], dtype=np.float32)


def at_cosine(cosine: float) -> Vector:
    """A unit vector whose cosine with APPEAL is exactly `cosine`."""
    return np.array([cosine, math.sqrt(1 - cosine**2)], dtype=np.float32)


def embed_appeal(img: Image.Image) -> Vector:
    return APPEAL


def noise(seed: int) -> Image.Image:
    pixels = np.random.default_rng(seed).integers(0, 255, (240, 320, 3), dtype=np.uint8)
    return Image.fromarray(pixels)


def saved(img: Image.Image, tmp_path: Path, name: str = "appeal.png") -> str:
    path = tmp_path / name
    img.save(path)
    return str(path)


def weak_hash_for(img: Image.Image) -> imagehash.ImageHash:
    """A registry hash 8 bits from the appeal's full hash: a weak pHash match."""
    bits = hash_appeal_image(img)["full"].hash.copy()
    bits.flat[:8] = ~bits.flat[:8]
    return imagehash.ImageHash(bits)


def index_of(hashes: tuple[IndexedHash, ...], vectors: dict[str, float]) -> ImageIndex:
    return ImageIndex(
        hashes, tuple(IndexedVector(e, f"{e}.jpg", at_cosine(c)) for e, c in vectors.items())
    )


def run(index: ImageIndex, path: str) -> tuple[Outcome, str | None, dict[str, object], str]:
    signal = check_image(Extracted(text="", image_paths=(path,)), index, embed_appeal)
    return signal.outcome, signal.entry_id, dict(signal.evidence), signal.reason


def test_clip_alone_at_095_or_more_is_a_match(tmp_path: Path) -> None:
    outcome, entry_id, evidence, reason = run(
        index_of((), {"sample-b": 0.96}), saved(noise(1), tmp_path)
    )

    assert (outcome, entry_id) == (Outcome.MATCHED, "sample-b")
    assert evidence["clip_cosine"] == pytest.approx(0.96, abs=1e-4)
    assert (
        reason
        == "A photo matches a verified fundraiser photo after cropping or editing (96% similar)."
    )


def test_clip_alone_below_095_is_not_a_match(tmp_path: Path) -> None:
    outcome, entry_id, evidence, _ = run(
        index_of((), {"sample-b": 0.94}), saved(noise(1), tmp_path)
    )

    assert (outcome, entry_id) == (Outcome.NOT_MATCHED, None)
    assert evidence["clip_cosine"] == pytest.approx(0.94, abs=1e-4)


def test_weak_phash_with_clip_090_on_the_same_entry_is_a_match(tmp_path: Path) -> None:
    img = noise(2)
    weak = IndexedHash("sample-a", "a.jpg", "full", weak_hash_for(img))
    outcome, entry_id, evidence, _ = run(
        index_of((weak,), {"sample-a": 0.92}), saved(img, tmp_path)
    )

    assert (outcome, entry_id, evidence["phash_strength"]) == (Outcome.MATCHED, "sample-a", "weak")
    assert evidence["clip_cosine"] == pytest.approx(0.92, abs=1e-4)


def test_weak_phash_and_clip_on_different_entries_is_not_a_match(tmp_path: Path) -> None:
    img = noise(2)
    weak = IndexedHash("sample-a", "a.jpg", "full", weak_hash_for(img))
    index = index_of((weak,), {"sample-a": 0.10, "sample-b": 0.93})
    outcome, entry_id, evidence, _ = run(index, saved(img, tmp_path))

    assert (outcome, entry_id, evidence["phash_strength"]) == (
        Outcome.NOT_MATCHED,
        "sample-a",
        "weak",
    )


def test_weak_phash_with_clip_below_090_is_not_a_match(tmp_path: Path) -> None:
    img = noise(2)
    weak = IndexedHash("sample-a", "a.jpg", "full", weak_hash_for(img))
    outcome, entry_id, _, _ = run(index_of((weak,), {"sample-a": 0.89}), saved(img, tmp_path))

    assert (outcome, entry_id) == (Outcome.NOT_MATCHED, "sample-a")


def test_a_strong_phash_match_records_the_clip_cosine_for_its_entry(tmp_path: Path) -> None:
    img = noise(3)
    strong = IndexedHash("sample-a", "a.jpg", "full", hash_appeal_image(img)["full"])
    index = index_of((strong,), {"sample-a": 0.91, "sample-b": 0.97})
    outcome, entry_id, evidence, _ = run(index, saved(img, tmp_path))

    assert (outcome, entry_id) == (Outcome.MATCHED, "sample-a")
    assert evidence["clip_cosine"] == pytest.approx(0.91, abs=1e-4)


def test_without_an_embedder_clip_never_runs(tmp_path: Path) -> None:
    index = index_of((), {"sample-b": 0.99})
    signal = check_image(Extracted(text="", image_paths=(saved(noise(1), tmp_path),)), index)

    assert (signal.outcome, signal.evidence["clip_cosine"]) == (Outcome.NOT_MATCHED, None)


def test_the_appeal_photo_and_its_band_are_embedded(tmp_path: Path) -> None:
    sizes: list[tuple[int, int]] = []

    def recording(img: Image.Image) -> Vector:
        sizes.append(img.size)
        return APPEAL

    screen = Image.new("RGB", (540, 1170), "white")
    draw = ImageDraw.Draw(screen)
    for top in (60, 100, 950, 990):
        draw.rectangle((30, top, 450, top + 15), fill=(150, 150, 150))
    screen.paste(noise(4).resize((540, 405)), (0, 300))
    check_image(
        Extracted(text="", image_paths=(saved(screen, tmp_path),)), index_of((), {}), recording
    )

    assert len(sizes) == 2
    assert sizes[0] == (473, 1024) and sizes[1][1] < sizes[1][0]


def test_index_embeds_photos_with_files_only(tmp_path: Path) -> None:
    noise(5).save(tmp_path / "a.png")
    entry = RegistryEntry.model_validate(
        {
            "id": "sample-a",
            "name": "a",
            "cause": "other",
            "story_text": "A made up story.",
            "official_url": "https://example.org/a",
            "payees": ["https://example.org/a"],
            "verified_by": "It is a made up sample fundraiser for the eval, not a real appeal.",
            "verified_source_url": "https://example.org/a",
            "images": [
                {"path": "a.png"},
                {
                    "source_url": "https://images.example/b.jpg",
                    "phashes": {"full": "c3a1f0e0d8b8b0f0"},
                },
            ],
            "sample": True,
        }
    )
    index = build_image_index([entry], base_dir=tmp_path, embed=embed_appeal)

    assert [(v.entry_id, v.image_ref) for v in index.vectors] == [("sample-a", "a.png")]
