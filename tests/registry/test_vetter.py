"""Planner A section 8: the vetter queue's parts that need no database."""

import logging

import pytest
from pydantic import SecretStr

from app.registry import vetter
from app.registry.loader import RegistryError, check_entry, load_registry
from app.registry.models import RegistryEntry
from app.shared.config import Settings

pytestmark = pytest.mark.anyio


def entry(**changes: object) -> RegistryEntry:
    url = "https://www.gofundme.com/f/example-x"
    fields: dict[str, object] = {
        "id": "vet-medical-example-x",
        "name": "Example X surgery fund",
        "cause": "medical",
        "story_text": "A made up story for tests.",
        "official_url": url,
        "payees": (url,),
        "verified_by": "A volunteer vetter compared this page with the organiser's posts.",
        "verified_source_url": url,
    }
    return RegistryEntry.model_validate(fields | changes)


def test_check_entry_holds_the_file_loaders_rules() -> None:
    check_entry(entry())
    with pytest.raises(RegistryError, match="official_url must also be listed in payees"):
        check_entry(entry(payees=("https://www.gofundme.com/f/example-other",)))
    with pytest.raises(RegistryError, match="ending in a full stop"):
        check_entry(entry(verified_by="A volunteer vetter compared this page"))


def test_every_shipped_file_still_passes_check_entry() -> None:
    for shipped in load_registry():
        check_entry(shipped)


async def test_the_app_starts_from_files_when_there_is_no_database(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="amanah")

    entries = await vetter.boot_entries(Settings(database_url=SecretStr("")))

    assert entries == []
    warnings = [r for r in caplog.records if r.name == "amanah.vetter"]
    assert [r.getMessage() for r in warnings] == [
        "registry starts from the files only: MissingSecretError"
    ]
