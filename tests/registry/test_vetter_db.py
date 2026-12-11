"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR.

Planner A section 8, tests 1 and 2, and the approved entries the boot registry reads.
"""

import asyncio
import logging
import secrets

import pytest
from test_pipeline import LI, NM, gives, make_deps, run, sig

from app.checks.signals import LinkFinding
from app.pipeline import Channel, CheckResult, save_check_result
from app.registry import vetter
from app.registry.models import RegistryEntry
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def unmatched_on(campaign: str) -> CheckResult:
    link = sig(LI, NM, finding=LinkFinding.KNOWN, final_url=campaign, page_title="Help Ahmed")
    return await run(make_deps(link=gives(link)), f"Please help Ahmed. Give at {campaign}")


async def rows_for(key: str) -> list[dict[str, object]]:
    async with await connect() as conn:
        cursor = await conn.execute(
            "select status, campaign_key, evidence, created_at from vetter_queue"
            " where campaign_key = %s",
            (key,),
        )
        return list(await cursor.fetchall())


@pytest.fixture
async def campaign() -> str:
    async with await connect() as conn:
        await create_schema(conn)
        await conn.commit()
    return f"https://www.gofundme.com/f/example-{secrets.token_hex(6)}"


async def test_1_an_unmatched_appeal_waits_with_no_sender_data(
    campaign: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="amanah")
    key = f"gofundme:{campaign.rsplit('/', 1)[1]}"

    public_id = await save_check_result(await unmatched_on(campaign), Channel.WHATSAPP)

    [row] = await rows_for(key)
    assert row["status"] == "pending" and row["created_at"] is not None
    evidence = row["evidence"]
    assert isinstance(evidence, dict)
    assert set(evidence) == set(vetter.Candidate.model_fields)
    assert evidence["check_public_id"] == public_id
    queued = [r.getMessage() for r in caplog.records if r.name == "amanah.vetter"]
    assert len(queued) == 1 and queued[0].startswith("vetter queued ")
    assert queued[0].endswith(" gofundme") and "Ahmed" not in queued[0]


async def test_2_the_same_campaign_is_queued_once_even_at_the_same_time(campaign: str) -> None:
    result = await unmatched_on(campaign)

    await save_check_result(result, Channel.WEB)
    await save_check_result(result, Channel.WEB)
    await asyncio.gather(*(save_check_result(result, Channel.WEB) for _ in range(4)))

    assert len(await rows_for(f"gofundme:{campaign.rsplit('/', 1)[1]}")) == 1


async def test_approved_entries_are_read_back_for_the_boot_registry(campaign: str) -> None:
    """One transaction, rolled back."""
    entry = RegistryEntry.model_validate(
        {
            "id": f"vet-medical-{secrets.token_hex(4)}",
            "name": "Example surgery fund",
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": campaign,
            "payees": (campaign,),
            "verified_by": "A volunteer vetter compared this page with the organiser's posts.",
            "verified_source_url": campaign,
        }
    )
    async with await connect() as conn:
        cursor = await conn.execute("insert into appeal (channel) values ('web') returning id")
        appeal = await cursor.fetchone()
        assert appeal is not None
        await conn.execute(
            "insert into vetter_queue (appeal_id, evidence, status, campaign_key, entry_id, entry)"
            " values (%s, '{}'::jsonb, 'approved', %s, %s, %s::jsonb)",
            (appeal["id"], campaign, entry.id, entry.model_dump_json()),
        )
        approved = await vetter.approved_entries(conn)
        await conn.rollback()

    assert entry in approved


async def test_create_schema_adds_the_queue_columns_to_an_older_table() -> None:
    """One transaction, rolled back."""
    async with await connect() as conn:
        await create_schema(conn)
        await conn.execute("drop table vetter_queue")
        await conn.execute(
            "create table vetter_queue (id bigint generated always as identity primary key,"
            " appeal_id bigint not null references appeal (id) on delete cascade,"
            " evidence jsonb not null, status text not null default 'pending',"
            " decided_by text, decided_at timestamptz)"
        )
        await create_schema(conn)
        cursor = await conn.execute(
            "select column_name from information_schema.columns where table_name = 'vetter_queue'"
        )
        columns = {row["column_name"] for row in await cursor.fetchall()}
        await conn.rollback()

    assert {"created_at", "campaign_key", "entry_id", "entry"} <= columns


async def test_a_bad_approved_row_is_skipped_and_the_good_ones_kept(
    campaign: str, caplog: pytest.LogCaptureFixture
) -> None:
    """One transaction, rolled back. One bad row must not drop every approval at boot."""
    caplog.set_level(logging.WARNING, logger="amanah")
    good = RegistryEntry.model_validate(
        {
            "id": f"vet-medical-{secrets.token_hex(4)}",
            "name": "Example surgery fund",
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": campaign,
            "payees": (campaign,),
            "verified_by": "A volunteer vetter compared this page with the organiser's posts.",
            "verified_source_url": campaign,
        }
    )
    bad = good.model_copy(update={"id": f"{good.id}-2", "verified_by": "No full stop here"})
    async with await connect() as conn:
        cursor = await conn.execute("insert into appeal (channel) values ('web') returning id")
        appeal = await cursor.fetchone()
        assert appeal is not None
        ids: list[int] = []
        for n, entry in enumerate((bad, good)):
            cursor = await conn.execute(
                "insert into vetter_queue"
                " (appeal_id, evidence, status, campaign_key, entry_id, entry)"
                " values (%s, '{}'::jsonb, 'approved', %s, %s, %s::jsonb) returning id",
                (appeal["id"], f"{campaign}-{n}", entry.id, entry.model_dump_json()),
            )
            row = await cursor.fetchone()
            assert row is not None
            ids.append(int(row["id"]))
        approved = await vetter.approved_entries(conn)
        await conn.rollback()

    assert good in approved and all(entry.id != bad.id for entry in approved)
    warnings = [r.getMessage() for r in caplog.records if r.name == "amanah.vetter"]
    assert warnings == [f"vetter entry {ids[0]} skipped: RegistryError"]
