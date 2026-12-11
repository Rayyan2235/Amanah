import pytest
from pydantic import ValidationError

from app.registry.models import RegistryImage

PHASH = "c3a1f0e0d8b8b0f0"
SOURCE = "https://images.example/cover.jpg"


def test_a_real_photo_is_stored_as_hashes_with_its_source() -> None:
    image = RegistryImage.model_validate({"source_url": SOURCE, "phashes": {"full": PHASH}})

    assert image.path is None
    assert image.phashes == {"full": PHASH}


def test_a_sample_photo_can_be_a_file_in_the_repo() -> None:
    assert RegistryImage(path="eval/test_set/images/a.png").phashes == {}


def test_an_image_needs_a_path_or_hashes() -> None:
    with pytest.raises(ValidationError, match="needs a path or phashes"):
        RegistryImage.model_validate({"source_url": SOURCE})


@pytest.mark.parametrize(
    "phashes",
    [{"full": "c3a1"}, {"full": "C3A1F0E0D8B8B0F0"}, {"full": "zza1f0e0d8b8b0f0"}, {"wide": PHASH}],
)
def test_rejects_malformed_hashes_and_unknown_variants(phashes: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        RegistryImage.model_validate({"source_url": SOURCE, "phashes": phashes})


def test_hashes_without_a_file_need_the_photo_source() -> None:
    with pytest.raises(ValidationError, match="needs a source_url"):
        RegistryImage.model_validate({"phashes": {"full": PHASH}})


def unit_vector(size: int = 512) -> list[float]:
    return [1 / size**0.5] * size


def test_clip_vec_is_optional() -> None:
    image = RegistryImage.model_validate({"source_url": SOURCE, "phashes": {"full": PHASH}})

    assert image.clip_vec is None


def test_clip_vec_is_stored_rounded_to_six_decimals() -> None:
    image = RegistryImage.model_validate(
        {"source_url": SOURCE, "phashes": {"full": PHASH}, "clip_vec": unit_vector()}
    )

    assert image.clip_vec is not None
    assert len(image.clip_vec) == 512
    assert image.clip_vec[0] == round(1 / 512**0.5, 6)


@pytest.mark.parametrize(
    ("clip_vec", "message"),
    [
        (unit_vector(511), "512"),
        ([float("nan")] + unit_vector()[1:], "finite"),
        ([float("inf")] + unit_vector()[1:], "finite"),
        ([v * 1.5 for v in unit_vector()], "unit length"),
    ],
)
def test_clip_vec_must_be_512_finite_floats_of_unit_length(
    clip_vec: list[float], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        RegistryImage.model_validate(
            {"source_url": SOURCE, "phashes": {"full": PHASH}, "clip_vec": clip_vec}
        )
