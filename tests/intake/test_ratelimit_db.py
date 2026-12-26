"""The rate limit stored in Postgres. Needs Postgres at DATABASE_URL: run with `pytest -m db`."""

import json

import pytest

from app.intake.ratelimit import count_recent_jobs
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def add_jobs(sender: str, count: int, seconds_ago: int, prefix: str) -> None:
    async with await connect() as conn:
        for i in range(count):
            await conn.execute(
                "insert into job (message_sid, sender_hash, payload, created_at)"
                " values (%s, %s, %s::jsonb, now() - make_interval(secs => %s))",
                (f"{prefix}{i}", sender, json.dumps({}), seconds_ago),
            )
        await conn.commit()


async def test_14_only_this_senders_jobs_in_the_last_minute_count() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("delete from job")
        await conn.commit()
    await add_jobs("first", 20, 5, "SMnew")
    await add_jobs("first", 5, 90, "SMold")
    await add_jobs("other", 3, 5, "SMother")

    assert await count_recent_jobs("first") == 20
    assert await count_recent_jobs("other") == 3
    assert await count_recent_jobs("nobody") == 0
