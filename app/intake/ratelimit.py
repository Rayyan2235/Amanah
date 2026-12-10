"""Rate limits (T4.4, plan section 8): 20 checks per rolling minute, per web address or number.

The web limit lives in memory, keyed by an HMAC of the address under a key made at start up and
never saved. WhatsApp counts the job rows saved for the sender's salted hash. Neither ever stores
or logs an address or a number (E52).
"""

import hashlib
import hmac
import math
import secrets
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic

from fastapi import Request

from app.shared.config import get_settings
from app.shared.db import connect
from app.shared.logging import get_logger

LIMIT = 20
WINDOW_S = 60.0
MAX_KEYS = 10_000

Clock = Callable[[], float]
JobCounter = Callable[[str], Awaitable[int]]

_LOG = get_logger(__name__)


@dataclass(frozen=True)
class Refused:
    retry_after_s: int


class RollingLimiter:
    """Allows LIMIT calls per key in any WINDOW_S. A refused call is not recorded, so waiting
    always works. Keys are kept in the order they were last allowed, so the stale ones and,
    past MAX_KEYS, the oldest ones are dropped from the front."""

    def __init__(
        self,
        *,
        limit: int = LIMIT,
        window_s: float = WINDOW_S,
        max_keys: int = MAX_KEYS,
        clock: Clock = monotonic,
    ) -> None:
        self._limit = limit
        self._window_s = window_s
        self._max_keys = max_keys
        self._clock = clock
        self._times: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._times)

    def hit(self, key: str) -> Refused | None:
        now = self._clock()
        self._drop_stale(now)
        times = self._times.get(key)
        if times is None:
            times = self._times[key] = deque()
        while times and times[0] <= now - self._window_s:
            times.popleft()
        if len(times) >= self._limit:
            wait = times[0] + self._window_s - now
            return Refused(max(1, math.ceil(wait)))
        times.append(now)
        self._times.move_to_end(key)
        while len(self._times) > self._max_keys:
            self._times.popitem(last=False)
        return None

    def _drop_stale(self, now: float) -> None:
        while self._times:
            key, times = next(iter(self._times.items()))
            if times and times[-1] > now - self._window_s:
                return
            del self._times[key]


def visitor_address(forwarded_for: str | None, peer: str | None, hops: int) -> str:
    """The entry `hops` places from the right of X-Forwarded-For: only trusted proxies write
    there. Entries further left come from the client and are ignored."""
    entries = [entry.strip() for entry in (forwarded_for or "").split(",") if entry.strip()]
    if hops >= 1 and len(entries) >= hops:
        return entries[-hops]
    return peer or ""


class WebLimiter:
    """Per address on POST /check. The address is never kept: only its HMAC under a key that
    exists in this process's memory alone."""

    def __init__(self, limiter: RollingLimiter | None = None) -> None:
        self._limiter = limiter or RollingLimiter()
        self._process_key = secrets.token_bytes(32)

    def key(self, request: Request) -> str:
        hops = get_settings().trusted_proxy_hops
        peer = request.client.host if request.client else None
        address = visitor_address(request.headers.get("x-forwarded-for"), peer, hops)
        return hmac.new(self._process_key, address.encode(), hashlib.sha256).hexdigest()

    def hit(self, request: Request) -> Refused | None:
        refused = self._limiter.hit(self.key(request))
        if refused is not None:
            _LOG.warning("rate limited (web)")
        return refused


_WEB = WebLimiter()


def web_limiter() -> WebLimiter:
    """The one web limiter for the process; tests override this dependency."""
    return _WEB


async def count_recent_jobs(sender_hash: str) -> int:
    """Jobs saved for this sender in the last WINDOW_S: only jobs cost a check."""
    async with await connect() as conn:
        cursor = await conn.execute(
            "select count(*) as n from job"
            " where sender_hash = %s and created_at > now() - make_interval(secs => %s)",
            (sender_hash, WINDOW_S),
        )
        row = await cursor.fetchone()
    return int(row["n"]) if row else 0


def job_counter() -> JobCounter:
    return count_recent_jobs
