import math
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

PhashVariant = Literal["full", "square", "portrait"]
PhashHex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
CLIP_DIMENSIONS = 512
CLIP_DECIMALS = 6
CLIP_NORM_TOLERANCE = 0.01


class RegistryImage(BaseModel):
    """Real photos are stored as hashes plus source_url, never as files (E20).

    Sample and demo photos may be files in the repo, given by path.
    """

    model_config = ConfigDict(frozen=True)

    path: str | None = None
    source_url: HttpUrl | None = None
    phashes: dict[PhashVariant, PhashHex] = {}
    clip_vec: tuple[float, ...] | None = None

    @field_validator("clip_vec")
    @classmethod
    def clip_vec_is_a_unit_vector(cls, vec: tuple[float, ...] | None) -> tuple[float, ...] | None:
        """The CLIP embedding of the photo (E45), from the model pinned in app.shared.config."""
        if vec is None:
            return None
        if len(vec) != CLIP_DIMENSIONS:
            raise ValueError(f"clip_vec needs exactly {CLIP_DIMENSIONS} values, got {len(vec)}")
        if not all(math.isfinite(v) for v in vec):
            raise ValueError("clip_vec values must be finite")
        if abs(math.hypot(*vec) - 1) > CLIP_NORM_TOLERANCE:
            raise ValueError("clip_vec must have unit length (L2 normalised)")
        return tuple(round(v, CLIP_DECIMALS) for v in vec)

    @model_validator(mode="after")
    def needs_a_photo_or_its_source(self) -> Self:
        if self.path is None and not self.phashes:
            raise ValueError("a registry image needs a path or phashes")
        if self.path is None and self.source_url is None:
            raise ValueError("a registry image without a path needs a source_url")
        return self


class RegistryEntry(BaseModel):
    """One verified fundraiser. This is also the shape of each JSON seed file in data/."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    cause: str
    story_text: str
    official_url: HttpUrl
    payees: tuple[str, ...]
    verified_by: str
    verified_source_url: HttpUrl
    images: tuple[RegistryImage, ...] = ()
    sample: bool = False
