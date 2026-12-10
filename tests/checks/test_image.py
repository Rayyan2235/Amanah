"""Spec: planner A plan section 2 (T1.3). Every image here is generated; no real photos."""

import random
from pathlib import Path
from typing import Any

import imagehash
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.checks import image as image_module
from app.checks.image import (
    ImageIndex,
    IndexedHash,
    build_image_index,
    check_image,
    hash_appeal_image,
    hash_registry_photo,
)
from app.checks.signals import CheckName, Outcome
from app.extract.schema import Extracted
from app.registry.models import RegistryEntry, RegistryImage


def photo(seed: int, size: tuple[int, int] = (400, 300)) -> Image.Image:
    """A textured stand in for a campaign photo: gradient, shapes and noise."""
    rng = random.Random(seed)
    width, height = size
    xs = np.linspace(0, 1, width)[None, :, None]
    ys = np.linspace(0, 1, height)[:, None, None]
    base = rng.random() * 120 + 60
    pixels = base + 80 * xs * rng.choice([-1, 1]) + 60 * ys * rng.choice([-1, 1])
    noise = np.random.default_rng(seed).normal(0, 12, (height, width, 3))
    img = Image.fromarray(np.clip(pixels + noise, 0, 255).astype("uint8"))
    draw = ImageDraw.Draw(img)
    for _ in range(12):
        x, y = rng.randrange(width), rng.randrange(height)
        r = rng.randrange(15, 80)
        colour = tuple(rng.randrange(256) for _ in range(3))
        shape = draw.ellipse if rng.random() < 0.5 else draw.rectangle
        shape((x - r, y - r, x + r, y + r), fill=colour)
    return img


def save(img: Image.Image, folder: Path, name: str, **options: Any) -> str:
    path = folder / name
    img.save(path, **options)
    return str(path)


def entry(entry_id: str, *images: RegistryImage) -> RegistryEntry:
    return RegistryEntry.model_validate(
        {
            "id": entry_id,
            "name": entry_id,
            "cause": "other",
            "story_text": "A made up story.",
            "official_url": "https://example.org/f",
            "payees": ["https://example.org/f"],
            "verified_by": "It is a made up sample fundraiser for the eval, not a real appeal.",
            "verified_source_url": "https://example.org/f",
            "images": images,
            "sample": True,
        }
    )


@pytest.fixture
def photo_a(tmp_path: Path) -> Image.Image:
    img = photo(1)
    img.save(tmp_path / "a.png")
    return img


@pytest.fixture
def index(tmp_path: Path, photo_a: Image.Image) -> ImageIndex:
    photo(2).save(tmp_path / "other.png")
    entries = [
        entry("sample-a", RegistryImage(path="a.png")),
        entry("sample-other", RegistryImage(path="other.png")),
    ]
    return build_image_index(entries, base_dir=tmp_path)


def check(index: ImageIndex, *paths: str) -> tuple[Outcome, str | None, dict[str, object]]:
    signal = check_image(Extracted(text="", image_paths=paths), index)
    assert signal.check is CheckName.IMAGE
    return signal.outcome, signal.entry_id, dict(signal.evidence)


def test_1_recompressed_and_resized_copy_matches(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    small = photo_a.resize((240, 180))
    outcome, entry_id, evidence = check(index, save(small, tmp_path, "c.jpg", quality=40))

    assert (outcome, entry_id) == (Outcome.MATCHED, "sample-a")
    assert isinstance(evidence["phash_distance"], int) and evidence["phash_distance"] <= 6
    assert evidence["appeal_variant"] == "full"


def test_2_exif_rotated_copy_matches(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6
    stored = photo_a.transpose(Image.Transpose.ROTATE_90)
    path = save(stored, tmp_path, "rotated.jpg", quality=90, exif=exif)

    assert check(index, path)[:2] == (Outcome.MATCHED, "sample-a")


def test_3_photo_inside_a_phone_screenshot_matches_by_band(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    screen = Image.new("RGB", (1080, 2340), "white")
    draw = ImageDraw.Draw(screen)
    for top in (120, 200, 280, 1900, 1980, 2060):
        draw.rectangle((60, top, 900, top + 30), fill=(150, 150, 150))
    screen.paste(photo_a.resize((1080, 810)), (0, 600))
    outcome, entry_id, evidence = check(index, save(screen, tmp_path, "shot.png"))

    assert (outcome, entry_id, evidence["appeal_variant"]) == (Outcome.MATCHED, "sample-a", "band")


def test_4_mirrored_copy_matches(tmp_path: Path, photo_a: Image.Image, index: ImageIndex) -> None:
    flipped = photo_a.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    outcome, entry_id, evidence = check(index, save(flipped, tmp_path, "m.png"))

    assert (outcome, entry_id, evidence["appeal_variant"]) == (
        Outcome.MATCHED,
        "sample-a",
        "mirror",
    )


def test_5_square_crop_matches_the_square_registry_variant(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    square = photo_a.crop((50, 0, 350, 300))
    outcome, entry_id, evidence = check(index, save(square, tmp_path, "sq.png"))

    assert (outcome, entry_id, evidence["registry_variant"]) == (
        Outcome.MATCHED,
        "sample-a",
        "square",
    )


@pytest.mark.parametrize("seed", range(10, 30))
def test_6_unrelated_photos_never_match(tmp_path: Path, index: ImageIndex, seed: int) -> None:
    outcome, entry_id, evidence = check(index, save(photo(seed), tmp_path, "u.png"))

    assert outcome is Outcome.NOT_MATCHED
    assert entry_id is None or evidence["phash_strength"] == "weak"


def test_7_near_blank_image_has_too_little_detail(tmp_path: Path, index: ImageIndex) -> None:
    blank = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(blank).text((20, 20), "please share", fill="black")

    assert check(index, save(blank, tmp_path, "blank.png"))[:2] == (Outcome.NO_INPUT, None)


def test_8_no_photo_is_no_input(index: ImageIndex) -> None:
    signal = check_image(Extracted(text="hello"), index)

    assert (signal.outcome, signal.reason) == (Outcome.NO_INPUT, "The appeal has no photo.")


def test_9_reports_which_appeal_photo_matched(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    unrelated = save(photo(40), tmp_path, "u.png")
    outcome, entry_id, evidence = check(index, unrelated, save(photo_a, tmp_path, "c.png"))

    assert (outcome, entry_id, evidence["appeal_image_index"]) == (Outcome.MATCHED, "sample-a", 1)


def test_10_unreadable_files_are_counted_and_skipped(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    broken = tmp_path / "broken.jpg"
    broken.write_text("not an image", encoding="utf-8")
    outcome, entry_id, evidence = check(index, str(broken), save(photo_a, tmp_path, "c.png"))

    assert (outcome, entry_id) == (Outcome.MATCHED, "sample-a")
    assert (evidence["images_unreadable"], evidence["images_checked"]) == (1, 1)


def test_11_a_weak_match_is_not_a_match(tmp_path: Path, photo_a: Image.Image) -> None:
    appeal_hash = hash_appeal_image(photo_a)["full"]
    bits = appeal_hash.hash.copy()
    bits.flat[:8] = ~bits.flat[:8]
    weak = IndexedHash("sample-a", "a.png", "full", imagehash.ImageHash(bits))
    outcome, entry_id, evidence = check(ImageIndex((weak,)), save(photo_a, tmp_path, "c.png"))

    assert (outcome, entry_id) == (Outcome.NOT_MATCHED, "sample-a")
    assert (evidence["phash_strength"], evidence["phash_distance"]) == ("weak", 8)


def test_12_ties_go_to_the_lower_entry_id(tmp_path: Path, photo_a: Image.Image) -> None:
    entries = [
        entry("sample-b", RegistryImage(path="a.png")),
        entry("sample-a", RegistryImage(path="a.png")),
    ]
    index = build_image_index(entries, base_dir=tmp_path)

    assert check(index, save(photo_a, tmp_path, "c.png"))[1] == "sample-a"


def test_13_a_hash_only_registry_photo_matches_and_names_its_source(
    tmp_path: Path, photo_a: Image.Image
) -> None:
    source = "https://images.example/cover.jpg"
    image = RegistryImage.model_validate(
        {"source_url": source, "phashes": hash_registry_photo(photo_a)}
    )
    index = build_image_index([entry("sample-a", image)], base_dir=tmp_path)
    outcome, entry_id, evidence = check(index, save(photo_a, tmp_path, "c.png"))

    assert (outcome, entry_id, evidence["registry_image"]) == (Outcome.MATCHED, "sample-a", source)


def test_registry_hashes_cover_the_three_feed_shapes(photo_a: Image.Image) -> None:
    assert set(hash_registry_photo(photo_a)) == {"full", "square", "portrait"}


def test_a_decompression_bomb_is_unreadable_not_a_crash(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    """A 196 megapixel PNG of a few hundred KB trips Pillow's bomb check (E41)."""
    huge = save(Image.new("1", (14000, 14000)), tmp_path, "huge.png")
    outcome, entry_id, evidence = check(index, huge, save(photo_a, tmp_path, "c.png"))

    assert (outcome, entry_id, evidence["images_unreadable"]) == (Outcome.MATCHED, "sample-a", 1)


def test_images_over_the_pixel_cap_are_refused_before_decoding(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(image_module, "MAX_PIXELS", photo_a.width * photo_a.height - 1)
    signal = check_image(Extracted(text="", image_paths=(save(photo_a, tmp_path, "c.png"),)), index)

    assert (signal.outcome, signal.evidence["images_unreadable"]) == (Outcome.NO_INPUT, 1)


def test_a_large_jpeg_still_matches(
    tmp_path: Path, photo_a: Image.Image, index: ImageIndex
) -> None:
    big = save(photo_a.resize((4000, 3000)), tmp_path, "big.jpg", quality=90)

    assert check(index, big)[:2] == (Outcome.MATCHED, "sample-a")
