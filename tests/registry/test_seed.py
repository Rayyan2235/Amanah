"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest

from app.registry.loader import load_registry
from app.registry.seed import seed
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def test_seed_writes_every_entry_and_can_run_again() -> None:
    registry = load_registry()
    async with await connect() as conn:
        await create_schema(conn)
        await seed(conn, registry)
        await seed(conn, registry)
        cursor = await conn.execute("select id, payees from registry_entry order by id")
        rows = await cursor.fetchall()
        await conn.rollback()

    assert [row["id"] for row in rows] == sorted(e.id for e in registry)
    first = registry.get(rows[0]["id"])
    assert first is not None and rows[0]["payees"] == list(first.payees)
