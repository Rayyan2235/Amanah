"""The labelled eval set (E13): sample registry, appeal cases, recorded http answers."""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, model_validator

from app.extract.schema import Payee
from app.registry.models import RegistryEntry
from app.verdict.codes import VerdictCode

TEST_SET_DIR = Path(__file__).parent / "test_set"
CASES_FILE = TEST_SET_DIR / "cases.json"
REGISTRY_DIR = TEST_SET_DIR / "registry"
RECORDED_HTTP_FILE = TEST_SET_DIR / "recorded_http.json"


class Bucket(StrEnum):
    EXACT_COPY = "exact_copy"
    ALTERED_COPY = "altered_copy"
    REAL = "real"
    REGISTERED_CHARITY = "registered_charity"
    UNKNOWN = "unknown"


class Alteration(StrEnum):
    CROP = "crop"
    FILTER = "filter"
    TEXT_OVERLAY = "text_overlay"
    SCREENSHOT_OF_SCREENSHOT = "screenshot_of_screenshot"
    MIRROR = "mirror"
    SQUARE_CROP = "square_crop"
    SCREENSHOT = "screenshot"
    BORDER_REMOVED = "border_removed"


class Need(StrEnum):
    """A check a case cannot pass without, so the report shows what a cut would cost."""

    CLIP_OR_IMAGE_VARIANT = "clip_or_image_variant"
    CHARITY_CHECK = "charity_check"


class EvalCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    bucket: Bucket
    text: str
    image_paths: tuple[str, ...] = ()
    image_text: str | None = Field(
        default=None,
        description=(
            "What the recorded extractor reports from the images (E30). An empty string means "
            "the images were read and hold no text; None means they were not read."
        ),
    )
    alteration: Alteration | None = None
    expected_payees: tuple[Payee, ...] = Field(
        default=(),
        description=(
            "Every payee in the text as written: payment handles, accounts, platform links, "
            "links whose host holds a platform name, and other links only after a giving label "
            "(E40). Not image text."
        ),
    )
    needs: tuple[Need, ...] = ()
    expected_code: VerdictCode
    expected_entry_id: str | None
    note: str

    @model_validator(mode="after")
    def _consistent(self) -> "EvalCase":
        if (self.bucket is Bucket.ALTERED_COPY) != (self.alteration is not None):
            raise ValueError(f"{self.id}: only altered copies carry an alteration")
        if self.image_text is not None and not self.image_paths:
            raise ValueError(f"{self.id}: image_text needs images")
        for payee in self.expected_payees:
            if payee.raw not in self.text:
                raise ValueError(f"{self.id}: expected payee {payee.raw!r} is not in the text")
        return self


class RecordedResponse(BaseModel):
    """One recorded answer for the fixture http client (E27).

    An address that is not recorded answers 200 at itself. body_path, relative to
    eval/test_set/, names a trimmed copy of the page for checks that read it offline.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: HttpUrl
    status: int
    final_url: HttpUrl
    body_path: str | None = None

    @model_validator(mode="after")
    def _body_stays_in_the_test_set(self) -> "RecordedResponse":
        if self.body_path is not None and not self.body_path.strip():
            raise ValueError(f"{self.url}: body_path must name a file; leave it out for no body")
        windows = PureWindowsPath(self.body_path or "")
        if self.body_path is not None and (
            windows.is_absolute() or windows.anchor or ".." in windows.parts
        ):
            raise ValueError(f"{self.url}: body_path must be relative to eval/test_set/")
        return self

    def body(self, test_set_dir: Path = TEST_SET_DIR) -> str | None:
        """The recorded page text, or None when only the status and final address are recorded."""
        if self.body_path is None:
            return None
        return (test_set_dir / self.body_path).read_text(encoding="utf-8")


@dataclass(frozen=True)
class ImageFixture:
    """One appeal image with the registry entry it was copied from (None for unknown images)."""

    case_id: str
    path: Path
    entry: RegistryEntry | None
    alteration: Alteration | None


def load_cases() -> list[EvalCase]:
    raw = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    return TypeAdapter(list[EvalCase]).validate_python(raw)


def load_sample_registry() -> list[RegistryEntry]:
    return [
        RegistryEntry.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted(REGISTRY_DIR.glob("*.json"))
    ]


def load_recorded_http() -> dict[str, RecordedResponse]:
    raw = json.loads(RECORDED_HTTP_FILE.read_text(encoding="utf-8"))
    responses = TypeAdapter(list[RecordedResponse]).validate_python(raw)
    missing = [
        response.body_path
        for response in responses
        if response.body_path is not None and not (TEST_SET_DIR / response.body_path).is_file()
    ]
    if missing:
        raise ValueError(f"recorded bodies missing under eval/test_set/: {missing}")
    return {str(response.url): response for response in responses}


def copy_image_fixtures() -> list[ImageFixture]:
    """Exact and altered copy images with the entry they copy, for tuning the image check."""
    entries = {entry.id: entry for entry in load_sample_registry()}
    return [
        ImageFixture(
            case.id, TEST_SET_DIR / path, entries[str(case.expected_entry_id)], case.alteration
        )
        for case in load_cases()
        if case.bucket in (Bucket.EXACT_COPY, Bucket.ALTERED_COPY)
        for path in case.image_paths
    ]


def unknown_image_fixtures() -> list[ImageFixture]:
    """Images from unknown appeals: none of them may match a registry photo."""
    return [
        ImageFixture(case.id, TEST_SET_DIR / path, None, None)
        for case in load_cases()
        if case.bucket is Bucket.UNKNOWN
        for path in case.image_paths
    ]
