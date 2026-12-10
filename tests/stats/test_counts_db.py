"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

from datetime import date

import pytest

from app.checks.signals import CheckName, Outcome, Signal
from app.extract.schema import Extracted
from app.pipeline import Channel, CheckResult, save_check_result
from app.registry.loader import load_registry
from app.shared.db import connect, create_schema
from app.stats.counts import read_counts
from app.verdict import GiveKind, VerdictCode, decide, render

pytestmark = [pytest.mark.db, pytest.mark.anyio]

REGISTRY = {entry.id: entry for entry in load_registry()}
REAL = next(entry for entry_id, entry in REGISTRY.items() if not entry_id.startswith("demo-"))
DEMO = REGISTRY["demo-surgery-fund"]


def result(code: VerdictCode, entry_id: str | None = None) -> CheckResult:
    signals = tuple(
        Signal(check=check, outcome=Outcome.NO_INPUT, reason="t") for check in CheckName
    )
    wording = render(
        decide(signals),
        entry=None,
        give_kind=GiveKind.GENERAL_CAMPAIGN,
        give_detail="",
        checked_on=date(2026, 12, 10),
    )
    return CheckResult(
        code=code,
        wording=wording,
        signals=signals,
        entry=REGISTRY[entry_id] if entry_id else None,
        give_url="https://www.launchgood.com/",
        give_kind=GiveKind.GENERAL_CAMPAIGN,
        give_detail="",
        extracted=Extracted(text=""),
        extractor="regex",
        ms_taken=5,
        checked_on=date(2026, 12, 10),
    )


async def empty_tables() -> None:
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("delete from appeal")
        await conn.commit()


async def test_1_only_real_web_and_whatsapp_checks_count() -> None:
    await empty_tables()
    copy = result(VerdictCode.COPY_DIFFERENT_PAYEE, REAL.id)
    await save_check_result(result(VerdictCode.NO_MATCH), Channel.WEB)
    await save_check_result(result(VerdictCode.NO_MATCH), Channel.WHATSAPP)
    await save_check_result(copy, Channel.WEB)
    await save_check_result(result(VerdictCode.NO_MATCH), Channel.EVAL)
    await save_check_result(result(VerdictCode.NO_MATCH), Channel.WEB, example=True)
    await save_check_result(result(VerdictCode.COPY_DIFFERENT_PAYEE, DEMO.id), Channel.WEB)

    counts = await read_counts()

    assert (counts.checks, counts.different_payee, counts.no_match) == (3, 1, 2)
    assert (counts.web, counts.whatsapp) == (2, 1)
    assert counts.since is not None


async def test_2_verified_counts_both_codes_and_give_taps_are_summed() -> None:
    await empty_tables()
    await save_check_result(result(VerdictCode.COPY_DIFFERENT_PAYEE, REAL.id), Channel.WEB)
    await save_check_result(result(VerdictCode.COPY_DIFFERENT_PAYEE, REAL.id), Channel.WEB)
    tapped = await save_check_result(
        result(VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL, REAL.id), Channel.WEB
    )
    async with await connect() as conn:
        await conn.execute("update check_result set give_taps = 3 where public_id = %s", (tapped,))
        await conn.commit()

    counts = await read_counts()

    assert counts.model_dump(exclude={"since"}) == {
        "checks": 3,
        "different_payee": 2,
        "verified": 1,
        "charity": 0,
        "no_match": 0,
        "give_taps": 3,
        "web": 3,
        "whatsapp": 0,
    }


async def test_an_empty_table_counts_zero_with_no_start_date() -> None:
    await empty_tables()
    counts = await read_counts()
    assert (counts.checks, counts.give_taps, counts.since) == (0, 0, None)


async def test_12_an_example_submission_is_saved_as_one() -> None:
    await empty_tables()
    example_id = await save_check_result(result(VerdictCode.NO_MATCH), Channel.WEB, example=True)
    real_id = await save_check_result(result(VerdictCode.NO_MATCH), Channel.WEB)

    async with await connect() as conn:
        cursor = await conn.execute(
            "select r.public_id, a.example from check_result r"
            " join appeal a on a.id = r.appeal_id order by r.id"
        )
        rows = await cursor.fetchall()

    assert [(row["public_id"], row["example"]) for row in rows] == [
        (example_id, True),
        (real_id, False),
    ]


async def test_create_schema_adds_example_to_an_older_appeal_table() -> None:
    """One transaction, rolled back: DDL is transactional, so no saved check is ever lost."""
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("insert into appeal (channel) values ('web')")
        await conn.execute("alter table appeal drop column example")
        await create_schema(conn)
        cursor = await conn.execute(
            "select bool_and(not example) as all_real, count(*) as n from appeal"
        )
        row = await cursor.fetchone()
        await conn.rollback()
    assert row is not None
    assert row["all_real"] is True
    assert row["n"] >= 1
