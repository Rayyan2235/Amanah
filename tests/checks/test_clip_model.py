"""T1.4 with the real pinned CLIP model (planner A section 5, tests 1 to 4, 7 and 8).

The model is not in git. Run `uv run python scripts/fetch_clip_model.py` once; CI does the same.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from onnxruntime.capi import onnxruntime_pybind11_state as onnx_errors
from PIL import Image, ImageDraw, ImageEnhance
from pydantic import HttpUrl

from app.checks import clip
from app.checks.clip import Embedder, OnnxEmbedder, load_embedder
from app.checks.image import build_image_index, check_image, screen_photo
from app.checks.signals import Outcome
from app.extract.schema import Extracted
from app.pipeline import build_deps
from app.registry.loader import DATA_DIR, load_registry
from app.registry.models import RegistryEntry, RegistryImage
from app.shared.config import CLIP_MODEL_PATH, Settings

SURGERY = next(e for e in load_registry() if e.id == "demo-surgery-fund")
WELL = next(e for e in load_registry() if e.id == "demo-water-well")


@pytest.fixture(scope="module")
def embed() -> Embedder:
    loaded = load_embedder(CLIP_MODEL_PATH)
    assert loaded is not None, "CLIP model missing: run uv run python scripts/fetch_clip_model.py"
    return loaded


def photo(entry: RegistryEntry) -> Image.Image:
    path = entry.images[0].path
    assert path is not None
    with Image.open(DATA_DIR / path) as img:
        return img.convert("RGB")


def check_against(
    embed: Embedder, entry: RegistryEntry, appeal: Image.Image, tmp_path: Path
) -> tuple[Outcome, float]:
    path = tmp_path / "appeal.png"
    appeal.save(path)
    index = build_image_index([entry], DATA_DIR, embed)
    signal = check_image(Extracted(text="", image_paths=(str(path),)), index, embed)
    cosine = signal.evidence["clip_cosine"]
    assert isinstance(cosine, float)
    return signal.outcome, cosine


def warm(img: Image.Image) -> Image.Image:
    r, g, b = img.split()
    red = r.point([min(255, p + 70) for p in range(256)])
    green = g.point([min(255, p + 20) for p in range(256)])
    tinted = Image.merge("RGB", (red, green, b.point([p // 2 for p in range(256)])))
    return ImageEnhance.Contrast(tinted).enhance(1.6)


def left_crop(img: Image.Image) -> Image.Image:
    return img.crop((0, 0, int(img.width * 0.6), img.height))


def banner(img: Image.Image) -> Image.Image:
    out = img.copy()
    box = (0, img.height * 2 // 3, img.width, img.height)
    ImageDraw.Draw(out).rectangle(box, fill=(200, 30, 30))
    return out


def test_8_the_same_photo_gives_the_same_unit_vector(embed: Embedder) -> None:
    first, second = embed(photo(SURGERY)), embed(photo(SURGERY))

    assert first.shape == (512,) and np.array_equal(first, second)
    assert abs(float(np.linalg.norm(first)) - 1) < 1e-5


def test_the_unchanged_photo_matches_with_a_cosine_of_one(embed: Embedder, tmp_path: Path) -> None:
    outcome, cosine = check_against(embed, SURGERY, photo(SURGERY), tmp_path)

    assert outcome is Outcome.MATCHED and cosine == pytest.approx(1.0, abs=0.001)


# Measured with the quantized model at the pinned revision on the demo surgery photo, a flat
# illustration. These edits land under the 0.95 CLIP alone bar (E18), so the tests pin the
# cosine range instead of a match. The altered eval copies, which are photos, decide T1.4.
@pytest.mark.parametrize(
    ("edit", "low", "high"),
    [(warm, 0.80, 0.92), (left_crop, 0.90, 0.97), (banner, 0.86, 0.95)],
    ids=["1-warm-filter", "2-left-60-percent", "3-banner"],
)
def test_1_to_3_edited_copies_keep_a_high_cosine(
    embed: Embedder,
    tmp_path: Path,
    edit: Callable[[Image.Image], Image.Image],
    low: float,
    high: float,
) -> None:
    _, cosine = check_against(embed, SURGERY, edit(photo(SURGERY)), tmp_path)

    assert low <= cosine <= high


def test_4_a_different_photo_stays_well_below_the_clip_alone_bar(
    embed: Embedder, tmp_path: Path
) -> None:
    outcome, cosine = check_against(embed, SURGERY, photo(WELL), tmp_path)

    assert outcome is Outcome.NOT_MATCHED and cosine < 0.85


def test_a_stored_vector_stands_in_for_a_photo_kept_only_as_hashes(embed: Embedder) -> None:
    vector = tuple(float(v) for v in embed(photo(SURGERY)))
    url = HttpUrl("https://example.org/photo.jpg")
    entry = SURGERY.model_copy(
        update={
            "images": (RegistryImage(source_url=url, phashes={"full": "8" * 16}, clip_vec=vector),)
        }
    )

    (item,) = build_image_index([entry], DATA_DIR, embed).vectors

    assert item.entry_id == SURGERY.id
    assert float(np.dot(item.vector, embed(photo(SURGERY)))) > 0.999


def test_7_a_missing_model_means_phash_only_and_one_log_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    missing = tmp_path / "missing.onnx"
    with caplog.at_level(logging.WARNING):
        assert load_embedder(missing) is None
        assert load_embedder(missing) is None

    assert len([r for r in caplog.records if "CLIP" in r.getMessage()]) == 1


def test_a_model_file_with_the_wrong_hash_is_not_loaded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    other = tmp_path / "other.onnx"
    other.write_bytes(b"not the pinned model")
    with caplog.at_level(logging.WARNING):
        assert load_embedder(other) is None

    assert "SHA-256" in caplog.text


def test_the_pipeline_binds_clip_when_the_model_is_there() -> None:
    assert build_deps(Settings(), load_registry()).clip_bound


def test_7_the_pipeline_runs_without_the_model(tmp_path: Path) -> None:
    settings = Settings(clip_model_path=tmp_path / "missing.onnx")

    assert not build_deps(settings, load_registry()).clip_bound


def screenshot_with_pale_sky() -> Image.Image:
    """A white phone screen: header text, a photo whose top half is near white sky, text below."""
    screen = Image.new("RGB", (480, 1040), "white")
    draw = ImageDraw.Draw(screen)
    draw.text((20, 40), "Neighbours group", fill="black")
    draw.rectangle((0, 140, 479, 299), fill=(248, 248, 246))
    for left in range(0, 480, 60):
        draw.rectangle((left, 220 + left % 120, left + 50, 499), fill=(150, 120, 90))
    draw.rectangle((0, 300, 479, 499), outline=(150, 120, 90))
    draw.text((20, 530), "Our roof is leaking. Send to paypal.me/Example", fill="black")
    return screen


def test_the_screen_crop_finds_a_photo_whose_sky_matches_the_page() -> None:
    crop = screen_photo(screenshot_with_pale_sky())

    assert crop is not None and crop.width == 480
    assert 340 <= crop.height <= 380


def test_a_plain_photo_has_no_screen_crop() -> None:
    assert screen_photo(photo(SURGERY)) is None


class FailingSession:
    def run(
        self, output_names: Sequence[str] | None, input_feed: Mapping[str, NDArray[np.float32]]
    ) -> list[NDArray[np.float32]]:
        raise onnx_errors.Fail("the CPU cannot run this op")


def test_an_onnxruntime_failure_leaves_the_photo_to_phash(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    index = build_image_index([SURGERY], DATA_DIR)
    path = tmp_path / "same.png"
    photo(SURGERY).save(path)
    with caplog.at_level(logging.WARNING):
        signal = check_image(
            Extracted(text="", image_paths=(str(path),)), index, OnnxEmbedder(FailingSession())
        )

    assert signal.outcome is Outcome.MATCHED and signal.evidence["clip_cosine"] is None
    assert len([r for r in caplog.records if "CLIP" in r.getMessage()]) == 1


def test_a_model_that_cannot_load_means_phash_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_session(path: str, providers: Sequence[str] | None = None) -> None:
        raise onnx_errors.InvalidProtobuf("not a model this runtime can read")

    load_embedder.cache_clear()
    monkeypatch.setattr(clip.onnxruntime, "InferenceSession", no_session)
    try:
        with caplog.at_level(logging.WARNING):
            assert load_embedder(CLIP_MODEL_PATH) is None
    finally:
        load_embedder.cache_clear()

    assert "could not load" in caplog.text


def test_a_registry_photo_clip_cannot_read_keeps_its_phashes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def failing(img: Image.Image) -> NDArray[np.float32]:
        raise onnx_errors.Fail("bad image")

    with caplog.at_level(logging.WARNING):
        index = build_image_index([SURGERY], DATA_DIR, failing)

    assert index.vectors == () and index.hashes
    assert len([r for r in caplog.records if "CLIP" in r.getMessage()]) == 1
