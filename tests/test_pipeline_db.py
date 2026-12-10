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
            "select r.verdict, r.matched_entry_id, r.give_url, r.ms_taken, r.give_taps,"
            " jsonb_array_length(r.signals) as signal_count, a.channel"
            " from check_result r join appeal a on a.id = r.appeal_id where r.id = %s",
            (result_id,),
        )
        row = await cursor.fetchone()
    assert row == {
        "verdict": "VERIFIED_MATCH",
        "matched_entry_id": "e1",
        "give_url": str(E1.official_url),
        "ms_taken": result.ms_taken,
        "give_taps": 0,
        "signal_count": 5,
        "channel": "web",
    }
