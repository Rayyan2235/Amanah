from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, HttpUrl, StringConstraints, model_validator

PhashVariant = Literal["full", "square", "portrait"]
PhashHex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]


class RegistryImage(BaseModel):
    """Real photos are stored as hashes plus source_url, never as files (E20).

    Sample and demo photos may be files in the repo, given by path.
    """

    model_config = ConfigDict(frozen=True)

    path: str | None = None
    source_url: HttpUrl | None = None
    phashes: dict[PhashVariant, PhashHex] = {}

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
