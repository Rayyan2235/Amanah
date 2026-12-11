"""Plan section 7.7 tests 6 to 9: the stats cache, with a fake query and an injected clock."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from app.shared.db import DatabaseError
from app.stats.counts import Counts, StatsCache

pytestmark = pytest.mark.anyio

START = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def counts(checks: int) -> Counts:
    return Counts(
        checks=checks,
        different_payee=0,
        verified=0,
        charity=0,
        no_match=checks,
        give_taps=0,
        web=checks,
        whatsapp=0,
        since=START,
    )


@dataclass
class Clock:
    now: datetime = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@dataclass
class Query:
    answers: list[Counts | Exception] = field(default_factory=list[Counts | Exception])
    sleep_s: float = 0.0
    runs: int = 0

    async def __call__(self) -> Counts:
        self.runs += 1
        await asyncio.sleep(self.sleep_s)
        answer = self.answers[min(self.runs, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


async def test_6_the_query_runs_at_most_once_a_minute() -> None:
    clock, query = Clock(), Query([counts(1), counts(2)])
    cache = StatsCache(query, clock=clock)

    first = await cache.get()
    clock.advance(10)
    second = await cache.get()
    clock.advance(51)
    third = await cache.get()

    assert query.runs == 2
    assert first is second
    assert first is not None and third is not None
    assert (first.counts.checks, third.counts.checks) == (1, 2)
    assert third.read_at == START + timedelta(seconds=61)


async def test_7_twenty_requests_on_a_stale_cache_run_one_query() -> None:
    query = Query([counts(5)], sleep_s=0.05)
    cache = StatsCache(query, clock=Clock())

    got = await asyncio.gather(*(cache.get() for _ in range(20)))

    assert query.runs == 1
    assert {snapshot.counts.checks for snapshot in got if snapshot} == {5}


async def test_8_a_database_error_keeps_the_old_copy_with_its_own_time() -> None:
    clock, query = Clock(), Query([counts(3), DatabaseError("connection refused")])
    cache = StatsCache(query, clock=clock)
    await cache.get()
    clock.advance(61)

    snapshot = await cache.get()

    assert query.runs == 2
    assert snapshot is not None
    assert (snapshot.counts.checks, snapshot.read_at) == (3, START)


async def test_8b_a_database_error_with_nothing_cached_gives_none() -> None:
    cache = StatsCache(Query([DatabaseError("connection refused")]), clock=Clock())
    assert await cache.get() is None


async def test_8c_a_failed_read_is_not_retried_by_every_visitor() -> None:
    clock, query = Clock(), Query([DatabaseError("down")])
    cache = StatsCache(query, clock=clock)
    for _ in range(5):
        await cache.get()
    clock.advance(61)
    await cache.get()
    assert query.runs == 2


async def test_9_a_query_past_its_timeout_still_answers() -> None:
    clock, query = Clock(), Query([counts(4)])
    cache = StatsCache(query, clock=clock, timeout_s=0.05)
    await cache.get()
    query.sleep_s = 1
    clock.advance(61)
    slow = StatsCache(Query([counts(9)], sleep_s=1), clock=clock, timeout_s=0.05)

    stale = await asyncio.wait_for(cache.get(), 0.5)
    nothing = await asyncio.wait_for(slow.get(), 0.5)

    assert query.runs == 2
    assert stale is not None
    assert (stale.counts.checks, stale.read_at) == (4, START)
    assert nothing is None
