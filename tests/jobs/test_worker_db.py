"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest
from test_worker import NUMBER, TEXT, FakePipeline, FakeTwilio, job

from app.intake.whatsapp import insert_job
from app.jobs.worker import PostgresJobs, Worker
from app.pipeline import save_check_result
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def fresh_schema() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("delete from job")
        await conn.commit()


async def test_18_a_job_ends_done_and_the_number_is_kept_nowhere() -> None:
    await fresh_schema()
    sid = "SM18" + "0" * 30
    job_id = await insert_job(sid, "hash-of-the-number", job().payload)
    assert job_id is not None
    assert await insert_job(sid, "hash-of-the-number", job().payload) is None

    twilio = FakeTwilio()
    await Worker(PostgresJobs(), twilio, FakePipeline(), save_check_result).run_one()

    assert twilio.deleted == [sid]
    async with await connect() as conn:
        cursor = await conn.execute(
            "select status, payload, attempts, last_error from job where id = %s", (job_id,)
        )
        assert await cursor.fetchone() == {
            "status": "done",
            "payload": {},
            "attempts": 1,
            "last_error": None,
        }
        for table in ("job", "appeal", "check_result"):
            cursor = await conn.execute(
                f"select count(*) as n from {table} t where t::text like %s or t::text like %s",
                ("%447700900123%", f"%{TEXT}%"),
            )
            assert await cursor.fetchone() == {"n": 0}, table
    assert NUMBER.endswith("447700900123")


async def test_14_cut_off_takes_running_and_stale_queued_jobs_only() -> None:
    await fresh_schema()
    ids = [await insert_job(f"SM14{i}", "h", job().payload) for i in range(3)]
    async with await connect() as conn:
        await conn.execute("update job set status = 'running' where id = %s", (ids[0],))
        await conn.execute(
            "update job set created_at = now() - interval '11 minutes' where id = %s", (ids[1],)
        )
        await conn.commit()

    twilio = FakeTwilio()
    await Worker(PostgresJobs(), twilio, FakePipeline(), save_check_result).recover()

    async with await connect() as conn:
        cursor = await conn.execute("select id, status, payload from job order by id")
        rows = await cursor.fetchall()
    assert [(row["status"], row["payload"] == {}) for row in rows] == [
        ("failed", True),
        ("failed", True),
        ("queued", False),
    ]
    assert len(twilio.sent) == 2
