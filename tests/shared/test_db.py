"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest

from app.shared.db import connect, create_schema, new_public_id

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def test_schema_creates_every_table_and_is_safe_to_rerun() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        await create_schema(conn)
        cursor = await conn.execute(
            "select table_name from information_schema.tables where table_schema = 'public'"
        )
        tables = {row["table_name"] for row in await cursor.fetchall()}
        await conn.rollback()

    assert {
        "registry_entry",
        "registry_image",
        "appeal",
        "appeal_image",
        "check_result",
        "vetter_queue",
        "job",
    } <= tables


async def test_check_result_starts_with_zero_give_taps() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        cursor = await conn.execute("insert into appeal (channel) values ('web') returning id")
        appeal = await cursor.fetchone()
        assert appeal is not None
        cursor = await conn.execute(
            "insert into check_result (public_id, appeal_id, signals, verdict, give_url, ms_taken)"
            " values (%s, %s, '[]', 'NO_MATCH', 'https://example.org', 10) returning give_taps",
            (new_public_id(), appeal["id"]),
        )
        result = await cursor.fetchone()
        await conn.rollback()

    assert result == {"give_taps": 0}


async def test_a_message_sid_makes_only_one_job() -> None:
    insert = (
        "insert into job (message_sid, payload) values ('SM1', '{}')"
        " on conflict (message_sid) do nothing"
    )
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute(insert)
        await conn.execute(insert)
        cursor = await conn.execute("select count(*) as n from job where message_sid = 'SM1'")
        count = await cursor.fetchone()
        await conn.rollback()

    assert count == {"n": 1}
