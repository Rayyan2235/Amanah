"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR.

The first start on a new, empty database: adding DATABASE_URL is the whole set up.
"""

import asyncio
import re
import secrets
from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.shared.config import get_settings
from app.shared.db import connect

pytestmark = pytest.mark.db


async def _admin(statement: str) -> None:
    async with await connect() as conn:
        await conn.set_autocommit(True)
        await conn.execute(statement.encode())


def run(statement: str) -> None:
    asyncio.run(_admin(statement), loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture
def new_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    name = f"amanah_boot_{secrets.token_hex(4)}"
    run(f"create database {name}")
    url = urlsplit(get_settings().require("database_url"))
    with monkeypatch.context() as patch:
        patch.setenv("DATABASE_URL", url._replace(path=f"/{name}").geturl())
        get_settings.cache_clear()
        yield
    get_settings.cache_clear()
    run(f"drop database {name} with (force)")


@pytest.mark.usefixtures("new_database")
def test_a_check_on_a_new_database_is_saved_shared_and_counted() -> None:
    loop = {"loop_factory": asyncio.SelectorEventLoop}
    with TestClient(app, backend_options=loop) as client:
        checked = client.post("/check", data={"text": "Please help one family with rent."})
        shared = re.search(r"/result/[\w-]{16}", checked.text)
        assert shared is not None
        saved = client.get(shared.group())
        stats = client.get("/stats")
    app.state.pipeline = None

    assert saved.status_code == 200
    assert stats.status_code == 200
    assert re.search(r"\b1\b", stats.text)
