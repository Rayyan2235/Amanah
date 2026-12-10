"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest
from test_pipeline import E1, IM, PA, M, gives, make_deps, payee_gives, run, sig

from app.pipeline import Channel, save_check_result
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def test_save_writes_one_appeal_and_one_result() -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, M, "e1")))
    result = await run(deps)
    async with await connect() as conn:
        await create_schema(conn)
        await conn.commit()

    result_id = await save_check_result(result, Channel.WEB)

    async with await connect() as conn:
        cursor = await conn.execute(
            "select r.verdict, r.matched_entry_id, r.give_url, r.give_kind, r.give_detail,"
            " r.ms_taken, r.give_taps,"
            " jsonb_array_length(r.signals) as signal_count, a.channel"
            " from check_result r join appeal a on a.id = r.appeal_id where r.id = %s",
            (result_id,),
        )
        row = await cursor.fetchone()
    assert row == {
        "verdict": "VERIFIED_MATCH",
        "matched_entry_id": "e1",
        "give_url": str(E1.official_url),
        "give_kind": "original_page",
        "give_detail": result.give_detail,
        "ms_taken": result.ms_taken,
        "give_taps": 0,
        "signal_count": 5,
        "channel": "web",
    }


async def test_create_schema_adds_the_give_columns_to_an_older_table() -> None:
    """One transaction, rolled back: DDL is transactional, so no saved result is ever lost."""
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("drop table check_result cascade")
        await conn.execute(
            "create table check_result (id bigint generated always as identity primary key,"
            " appeal_id bigint not null references appeal (id) on delete cascade,"
            " signals jsonb not null, verdict text not null, matched_entry_id text,"
            " give_url text not null, ms_taken integer not null,"
            " give_taps integer not null default 0,"
            " created_at timestamptz not null default now())"
        )
        await create_schema(conn)
        cursor = await conn.execute(
            "select column_name from information_schema.columns"
            " where table_name = 'check_result' and column_name in ('give_kind', 'give_detail')"
        )
        columns = {row["column_name"] for row in await cursor.fetchall()}
        await conn.rollback()
    assert columns == {"give_kind", "give_detail"}
