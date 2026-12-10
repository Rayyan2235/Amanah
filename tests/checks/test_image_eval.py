"""C1 against the tester's eval images (E13). Altered copies pHash misses go to CLIP (T1.4)."""

from functools import cache

import pytest

from app.checks.image import ImageIndex, build_image_index, check_image
from app.checks.signals import Outcome
from app.extract.schema import Extracted
from eval.cases import (
    TEST_SET_DIR,
    Alteration,
    ImageFixture,
    copy_image_fixtures,
    load_sample_registry,
    unknown_image_fixtures,
)

HANDLED_BY_PHASH = (None, Alteration.MIRROR, Alteration.SQUARE_CROP)


@cache
def sample_index() -> ImageIndex:
    return build_image_index(load_sample_registry(), base_dir=TEST_SET_DIR)


def fixture_id(fixture: ImageFixture) -> str:
    return f"{fixture.case_id}-{fixture.path.stem}"


@pytest.mark.parametrize(
    "fixture",
    [f for f in copy_image_fixtures() if f.alteration in HANDLED_BY_PHASH],
    ids=fixture_id,
)
def test_exact_mirrored_and_square_copies_match_their_entry(fixture: ImageFixture) -> None:
    signal = check_image(Extracted(text="", image_paths=(str(fixture.path),)), sample_index())

    assert fixture.entry is not None
    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, fixture.entry.id)


@pytest.mark.parametrize("fixture", unknown_image_fixtures(), ids=fixture_id)
def test_unknown_images_never_match(fixture: ImageFixture) -> None:
    signal = check_image(Extracted(text="", image_paths=(str(fixture.path),)), sample_index())

    assert signal.outcome is not Outcome.MATCHED
