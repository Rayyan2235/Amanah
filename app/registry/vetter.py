"""T5.1: unmatched campaign pages waiting for a volunteer vetter (planner A section 8).

The registry sits below the pipeline, so the pipeline decides what is a candidate and this module
only stores it. Pending and approved live in vetter_queue, never on the entry: an approved entry is
an ordinary RegistryEntry, kept in the row's entry column so a reseed of the files keeps it.
"""

import asyncio

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.registry.loader import RegistryError, check_entry
from app.registry.models import RegistryEntry
from app.shared.config import MissingSecretError, Settings
from app.shared.db import Connection, DatabaseError, connect
from app.shared.logging import get_logger

STORY_LIMIT = 4000
BOOT_TIMEOUT_S = 5.0

_LOG = get_logger("vetter")


class QueuedPayee(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str
    raw: str


class Candidate(BaseModel):
    """What a vetter needs to check a campaign page by hand, and nothing about the sender."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    campaign_key: str
    official_url: str
    page_title: str | None
    payees: tuple[QueuedPayee, ...]
    links: tuple[str, ...]
    story_text: str = Field(max_length=STORY_LIMIT)
    check_public_id: str


async def queue_candidate(conn: Connection, appeal_id: int, candidate: Candidate) -> int | None:
    """Queue a campaign once. None when a pending or approved row already holds its key.

    It runs inside the caller's transaction, so a second save of the same campaign is skipped by
    the partial unique index rather than raised, which would undo the saved result too.
    """
    cursor = await conn.execute(
        "insert into vetter_queue (appeal_id, evidence, campaign_key) values (%s, %s::jsonb, %s)"
        " on conflict (campaign_key) where status in ('pending', 'approved') do nothing"
        " returning id",
        (appeal_id, candidate.model_dump_json(), candidate.campaign_key),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    queue_id = int(row["id"])
    _LOG.info("vetter queued %s %s", queue_id, candidate.campaign_key.partition(":")[0])
    return queue_id


async def approved_entries(conn: Connection) -> list[RegistryEntry]:
    """Every approved entry that still passes the registry's rules.

    A bad row is skipped with a warning naming only its queue id, so one row cannot drop every
    approval at boot.
    """
    cursor = await conn.execute(
        "select id, entry from vetter_queue where status = 'approved' and entry is not null"
        " order by id"
    )
    entries: list[RegistryEntry] = []
    for row in await cursor.fetchall():
        try:
            entry = RegistryEntry.model_validate(row["entry"])
            check_entry(entry)
        except (ValidationError, RegistryError) as error:
            _LOG.warning("vetter entry %s skipped: %s", row["id"], type(error).__name__)
            continue
        entries.append(entry)
    return entries


async def boot_entries(settings: Settings | None = None) -> list[RegistryEntry]:
    """Approved entries for the boot registry. The app must start without the database."""
    try:
        async with asyncio.timeout(BOOT_TIMEOUT_S), await connect(settings) as conn:
            return await approved_entries(conn)
    except (MissingSecretError, DatabaseError, TimeoutError) as error:
        _LOG.warning("registry starts from the files only: %s", type(error).__name__)
        return []
