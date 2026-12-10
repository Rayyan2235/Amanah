"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest
from test_worker import NUMBER, TEXT, FakePipeline, FakeTwilio, job

from app.intake.whatsapp import insert_job
from app.jobs.worker import CUT_OFF_AFTER_S, PostgresJobs, Worker
from app.pipeline import save_check_result
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def fresh_schema() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("delete from job")
        await conn.commit()


async def number_or_text_rows() -> dict[str, int]:
    found: dict[str, int] = {}
    async with await connect() as conn:
        for table in ("job", "appeal", "check_result"):
            cursor = await conn.execute(
                f"select count(*) as n from {table} t where t::text like %s or t::text like %s",
                ("%447700900123%", f"%{TEXT}%"),
            )
            row = await cursor.fetchone()
            found[table] = row["n"] if row else -1
    return found


async def job_row(job_id: int) -> dict[str, object] | None:
    async with await connect() as conn:
        cursor = await conn.execute(
            "select status, payload, attempts, last_error from job where id = %s", (job_id,)
        )
        return await cursor.fetchone()


NOWHERE = {"job": 0, "appeal": 0, "check_result": 0}


async def test_18_a_job_ends_done_and_the_number_is_kept_nowhere() -> None:
    await fresh_schema()
    sid = "SM18" + "0" * 30
    job_id = await insert_job(sid, "hash-of-the-number", job().payload)
    assert job_id is not None
    assert await insert_job(sid, "hash-of-the-number", job().payload) is None
    assert (await number_or_text_rows())["job"] == 1

    twilio = FakeTwilio()
    await Worker(PostgresJobs(), twilio, FakePipeline(), save_check_result).run_one()

    assert twilio.deleted == [sid]
    assert twilio.sent[0][0] == NUMBER
    assert await job_row(job_id) == {
        "status": "done",
        "payload": {},
        "attempts": 1,
        "last_error": None,
    }
    assert await number_or_text_rows() == NOWHERE


async def test_18b_a_failed_job_keeps_the_number_nowhere_either() -> None:
    """E52: the unreadable screenshot path ends failed, and wipes the payload just the same."""
    await fresh_schema()
    job_id = await insert_job("SM18b", "hash-of-the-number", job().payload)
    assert job_id is not None

    twilio = FakeTwilio(download_fails_at=1)
    await Worker(PostgresJobs(), twilio, FakePipeline(), save_check_result).run_one()

    assert await job_row(job_id) == {
        "status": "failed",
        "payload": {},
        "attempts": 1,
        "last_error": "UnreadableMedia",
    }
    assert await number_or_text_rows() == NOWHERE


async def test_14_cut_off_takes_old_running_and_stale_queued_jobs_only() -> None:
    """A running job younger than CUT_OFF_AFTER_S may be finishing on the old VM: left alone."""
    await fresh_schema()
    ids = [await insert_job(f"SM14{i}", "h", job().payload) for i in range(4)]
    async with await connect() as conn:
        await conn.execute(
            "update job set status = 'running',"
            " updated_at = now() - make_interval(secs => %s) where id = %s",
            (CUT_OFF_AFTER_S + 1, ids[0]),
        )
        await conn.execute("update job set status = 'running' where id = %s", (ids[1],))
        await conn.execute(
            "update job set created_at = now() - interval '11 minutes' where id = %s", (ids[2],)
        )
        await conn.commit()

    twilio = FakeTwilio()
    await Worker(PostgresJobs(), twilio, FakePipeline(), save_check_result).recover()

    async with await connect() as conn:
        cursor = await conn.execute("select id, status, payload from job order by id")
        rows = await cursor.fetchall()
    assert [(row["status"], row["payload"] == {}) for row in rows] == [
        ("failed", True),
        ("running", False),
        ("failed", True),
        ("queued", False),
    ]
    assert len(twilio.sent) == 2
