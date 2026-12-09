from pydantic import BaseModel, ConfigDict, HttpUrl


class RegistryImage(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    source_url: HttpUrl | None = None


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
