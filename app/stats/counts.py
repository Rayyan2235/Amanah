"""The stats page's counts (plan section 7.2), read from a copy refreshed at most once a minute.

Nothing in the check path reads or writes this, so a check never waits on /stats.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from app.pipeline import settle
from app.shared.db import connect
from app.shared.logging import get_logger

MAX_AGE_S = 60.0
QUERY_TIMEOUT_S = 2.0
_LOG = get_logger(__name__)

# Only real donors' checks count: web or WhatsApp, not an example button, not a demo- entry (E28).
COUNTS_SQL = """
select count(*) as checks,
       count(*) filter (where r.verdict = 'COPY_DIFFERENT_PAYEE') as different_payee,
       count(*) filter (
           where r.verdict in ('VERIFIED_MATCH', 'VERIFIED_MATCH_GIVE_VIA_ORIGINAL')
       ) as verified,
       count(*) filter (where r.verdict = 'REGISTERED_CHARITY') as charity,
       count(*) filter (where r.verdict = 'NO_MATCH') as no_match,
       coalesce(sum(r.give_taps), 0) as give_taps,
       count(*) filter (where a.channel = 'web') as web,
       count(*) filter (where a.channel = 'whatsapp') as whatsapp,
       min(r.created_at) as since
from check_result r join appeal a on a.id = r.appeal_id
where a.channel in ('web', 'whatsapp')
  and not a.example
  and (r.matched_entry_id is null or r.matched_entry_id not like 'demo-%')
"""


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    checks: int
    different_payee: int
    verified: int
    charity: int
    no_match: int
    give_taps: int
    web: int
    whatsapp: int
    since: datetime | None


@dataclass(frozen=True)
class Snapshot:
    counts: Counts
    read_at: datetime


CountsQuery = Callable[[], Awaitable[Counts]]
Clock = Callable[[], datetime]


async def read_counts() -> Counts:
    async with await connect() as conn:
        cursor = await conn.execute(COUNTS_SQL)
        row = await cursor.fetchone()
    if row is None:
        raise RuntimeError("the counts query returned no row")
    return Counts.model_validate(row)


def utc_now() -> datetime:
    return datetime.now(UTC)


class StatsCache:
    """Holds the last counts read. A stale copy is refreshed by one request at a time.

    A failed or slow read keeps the old copy, and the next try waits a full MAX_AGE_S, so a
    database that is down is not asked again by every visitor.
    """

    def __init__(
        self,
        query: CountsQuery = read_counts,
        *,
        clock: Clock = utc_now,
        max_age_s: float = MAX_AGE_S,
        timeout_s: float = QUERY_TIMEOUT_S,
    ) -> None:
        self._query = query
        self._clock = clock
        self._max_age_s = max_age_s
        self._timeout_s = timeout_s
        self._snapshot: Snapshot | None = None
        self._tried_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def get(self) -> Snapshot | None:
        if self._fresh():
            return self._snapshot
        async with self._lock:
            if self._fresh():
                return self._snapshot
            self._tried_at = self._clock()
            counts = await settle(self._query(), self._timeout_s)
            if isinstance(counts, Exception):
                _LOG.error("stats counts not read after %s", type(counts).__name__)
            else:
                self._snapshot = Snapshot(counts, self._tried_at)
        return self._snapshot

    def _fresh(self) -> bool:
        tried_at = self._tried_at
        return tried_at is not None and (self._clock() - tried_at).total_seconds() < self._max_age_s
