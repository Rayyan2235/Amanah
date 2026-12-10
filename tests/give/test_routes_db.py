"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest

from app.give.routes import count_tap
from app.shared.db import connect, create_schema, new_public_id

pytestmark = [pytest.mark.db, pytest.mark.anyio]

SAVED = "https://www.launchgood.com/v4/campaign/example-saved-campaign"


async def test_12_count_tap_adds_one_and_returns_the_saved_url() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        cursor = await conn.execute(
            "insert into appeal (channel) values ('web') returning id",
        )
        appeal = await cursor.fetchone()
        assert appeal is not None
        cursor = await conn.execute(
            "insert into check_result (public_id, appeal_id, signals, verdict, give_url, ms_taken)"
            " values (%s, %s, '[]'::jsonb, 'NO_MATCH', %s, 1) returning id, public_id",
            (new_public_id(), appeal["id"], SAVED),
        )
        row = await cursor.fetchone()
        assert row is not None
        await conn.commit()

    assert await count_tap(row["public_id"]) == SAVED
    assert await count_tap(row["public_id"]) == SAVED

    async with await connect() as conn:
        cursor = await conn.execute(
            "select give_taps from check_result where id = %s", (row["id"],)
        )
        taps = await cursor.fetchone()
    assert taps == {"give_taps": 2}


async def test_14_count_tap_on_an_unknown_id_is_none() -> None:
    assert await count_tap("zZ9yY8xX7wW6vV5u") is None
