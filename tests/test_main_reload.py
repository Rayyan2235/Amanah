"""T5.1: main.py's reload for the vetter console swaps in files plus approved rows."""

import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from test_pipeline import E1

from app import main
from app.main import app, reload_registry, story_owner
from app.pipeline import LiveDeps
from app.registry.loader import load_registry
from app.shared.db import Connection

pytestmark = pytest.mark.anyio


@pytest.fixture(scope="module")
def started() -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client
    app.state.pipeline = None


async def test_a_reload_swaps_in_the_files_and_the_approved_rows(
    started: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Opened:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *exc: object) -> None:
            return None

    async def connect() -> Opened:
        return Opened()

    async def approved(conn: Connection) -> list[object]:
        return [replace_entry]

    replace_entry = E1.model_copy(update={"id": "vet-medical-example"})
    monkeypatch.setattr(main, "connect", connect)
    monkeypatch.setattr(main.vetter, "approved_entries", approved)
    live: LiveDeps = app.state.live

    assert await reload_registry() is True
    assert live.current.registry.get("vet-medical-example") == replace_entry
    assert len(live.current.registry) == len(load_registry()) + 1
    assert started


async def test_13_a_reload_that_cannot_reach_the_database_says_so_and_keeps_the_checks(
    started: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR, logger="amanah")
    live: LiveDeps = app.state.live
    before = live.current

    reloaded = await reload_registry()

    assert reloaded is False and live.current is before and started
    assert [r.getMessage() for r in caplog.records] == [
        "registry not reloaded after MissingSecretError"
    ]


async def test_story_owner_names_the_entry_whose_story_the_live_checks_hold(
    started: TestClient,
) -> None:
    flood = load_registry().get("gfm-disaster-flood-fund-2026")
    assert flood is not None and started

    assert await story_owner(flood.story_text) == flood.name
    assert await story_owner("A short note about a bake sale at the community hall.") is None
