"""Plan section 8.7 tests 1 to 9, with an injected clock. Tests 10 to 12 are in test_whatsapp.py,
13 in tests/verdict/test_banned_words.py and 14 in test_ratelimit_db.py.

Tests 8 and 9 drive a stand-in for POST /check until #30 brings the real one.
"""

import logging
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.testclient import TestClient

from app.intake.ratelimit import LIMIT, RollingLimiter, WebLimiter, visitor_address, web_limiter

VISITOR = "203.0.113.9"
FORGED = "198.51.100.7"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def test_1_the_21st_call_in_a_minute_is_refused(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)

    allowed = [limiter.hit("one") for _ in range(LIMIT)]
    clock.now += 15
    refused = limiter.hit("one")

    assert allowed == [None] * LIMIT
    assert refused is not None
    assert refused.retry_after_s == 45


def test_1b_retry_after_is_at_least_one_second(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)
    for _ in range(LIMIT):
        limiter.hit("one")
    clock.now += 59.9

    refused = limiter.hit("one")

    assert refused is not None
    assert refused.retry_after_s == 1


def test_2_a_minute_after_the_first_call_it_is_allowed_again(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)
    for _ in range(LIMIT):
        limiter.hit("one")
    assert limiter.hit("one") is not None

    clock.now += 60

    assert limiter.hit("one") is None


def test_3_refused_calls_do_not_push_the_window_forward(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)
    for _ in range(LIMIT):
        limiter.hit("one")
    for _ in range(30):
        clock.now += 1.9
        assert limiter.hit("one") is not None

    clock.now = 1060.0

    assert limiter.hit("one") is None


def test_each_key_has_its_own_limit(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)
    for _ in range(LIMIT):
        limiter.hit("one")

    assert limiter.hit("one") is not None
    assert limiter.hit("two") is None


@pytest.mark.parametrize(
    ("header", "hops", "address"),
    [
        (f"{FORGED}, {VISITOR}", 1, VISITOR),
        (f"made up, {FORGED},{VISITOR}", 1, VISITOR),
        (f"{FORGED}, {VISITOR}", 2, FORGED),
        (None, 1, "10.0.0.5"),
        ("", 1, "10.0.0.5"),
        (VISITOR, 2, "10.0.0.5"),
        (f"{FORGED}, , {VISITOR}", 1, VISITOR),
    ],
    ids=["4-hops-1", "4-forged-left", "5-hops-2", "6-no-header", "6-empty", "6-too-few", "blank"],
)
def test_4_to_6_the_address_is_counted_from_the_right(
    header: str | None, hops: int, address: str
) -> None:
    assert visitor_address(header, "10.0.0.5", hops) == address


def request(forwarded_for: str | None, peer: str = "10.0.0.5") -> Request:
    headers = [] if forwarded_for is None else [(b"x-forwarded-for", forwarded_for.encode())]
    return Request({"type": "http", "headers": headers, "client": (peer, 4000)})


def test_4_a_forged_left_entry_shares_the_visitors_key() -> None:
    limiter = WebLimiter()

    key = limiter.key(request(f"{FORGED}, {VISITOR}"))

    assert limiter.key(request(f"192.0.2.1, {VISITOR}")) == key
    assert limiter.key(request(VISITOR, peer="10.0.0.6")) == key
    assert limiter.key(request(f"{FORGED}, 192.0.2.1")) != key
    assert VISITOR not in key


def test_the_key_is_not_the_same_in_another_process() -> None:
    assert WebLimiter().key(request(VISITOR)) != WebLimiter().key(request(VISITOR))


def test_7_at_most_10000_keys_and_the_oldest_go_first(clock: Clock) -> None:
    limiter = RollingLimiter(limit=1, clock=clock)
    for i in range(10_001):
        limiter.hit(f"key-{i}")

    assert len(limiter) == 10_000
    assert limiter.hit("key-0") is None
    assert limiter.hit("key-2") is not None


def test_keys_with_nothing_left_in_the_window_are_dropped(clock: Clock) -> None:
    limiter = RollingLimiter(clock=clock)
    for i in range(50):
        limiter.hit(f"key-{i}")
    clock.now += 60

    limiter.hit("late")

    assert len(limiter) == 1


def stand_in_for_check(calls: list[str]) -> FastAPI:
    """The order POST /check keeps: the limiter first, before the body or the pipeline."""
    stub = FastAPI()

    @stub.post("/check")
    async def check(
        request: Request, limiter: Annotated[WebLimiter, Depends(web_limiter)]
    ) -> Response:
        refused = limiter.hit(request)
        if refused is not None:
            headers = {"Retry-After": str(refused.retry_after_s)}
            return PlainTextResponse("too many", status_code=429, headers=headers)
        calls.append((await request.body()).decode())
        return PlainTextResponse("checked")

    return stub


@pytest.fixture
def calls() -> list[str]:
    return []


def test_8_the_21st_example_check_from_one_address_is_refused(calls: list[str]) -> None:
    stub = stand_in_for_check(calls)
    limiter = WebLimiter()
    stub.dependency_overrides[web_limiter] = lambda: limiter
    client = TestClient(stub)

    statuses = [
        client.post(
            "/check",
            data={"example": "copy"},
            headers={"x-forwarded-for": f"192.0.2.{i}, {VISITOR}"},
        ).status_code
        for i in range(LIMIT + 1)
    ]

    assert statuses == [200] * LIMIT + [429]
    assert calls == ["example=copy"] * LIMIT


def test_9_a_refusal_logs_no_address(calls: list[str], caplog: pytest.LogCaptureFixture) -> None:
    stub = stand_in_for_check(calls)
    limiter = WebLimiter()
    stub.dependency_overrides[web_limiter] = lambda: limiter
    client = TestClient(stub)
    with caplog.at_level(logging.DEBUG):
        responses = [
            client.post("/check", data={"example": "copy"}, headers={"x-forwarded-for": VISITOR})
            for _ in range(LIMIT + 1)
        ]

    assert responses[-1].status_code == 429
    assert int(responses[-1].headers["retry-after"]) >= 1
    assert "rate limited (web)" in caplog.text
    assert VISITOR not in caplog.text
