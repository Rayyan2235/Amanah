"""Planner A section 8 with E60: the vetter console's login, pages, approve and reject.

A fake store stands in for vetter_queue here; tests/registry/test_vetter_db.py runs the same
steps on Postgres. Tests are numbered as in the spec.
"""

import asyncio
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import partial
from html import unescape
from typing import Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.pipeline import Appeal, Channel, LiveDeps, build_deps, vetter_candidate
from app.registry import vetter
from app.registry.loader import Registry, load_registry
from app.registry.models import RegistryEntry
from app.registry.vetter import (
    COOKIE,
    LOCK_AFTER,
    Candidate,
    IdTaken,
    LoginGuard,
    QueuedPayee,
    QueueRow,
    build_router,
    session_cookie,
)
from app.shared.banned import BANNED_WORDS
from app.shared.config import Settings, get_settings
from app.shared.http import FetchResult
from app.verdict import VerdictCode

TOKEN = "a-test-admin-token-that-is-forty-chars-x"
CAMPAIGN = "https://www.gofundme.com/f/example-x"
STORY = (
    "Ahmed's family lost their home in the flood. This fund pays for a new roof, two beds and "
    "school books for the three children, and every update is posted on the campaign page."
)
PAYPAL = "paypal.me/example-ahmed"
BANK = "sort code 12-34-56 account 12345678"
NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


def candidate(**changes: object) -> Candidate:
    fields: dict[str, object] = {
        "campaign_key": "gofundme:example-x",
        "official_url": CAMPAIGN,
        "page_title": "Help Ahmed rebuild",
        "payees": (
            QueuedPayee(kind="paypal", raw=PAYPAL),
            QueuedPayee(kind="bank_account", raw=BANK),
        ),
        "links": (CAMPAIGN,),
        "story_text": STORY,
        "check_public_id": "aB3dE5fG7hJ9kL1m",
    }
    return Candidate.model_validate(fields | changes)


def row(
    queue_id: int = 1,
    status: Literal["pending", "approved", "rejected"] = "pending",
    **changes: object,
) -> QueueRow:
    evidence = candidate(**changes) if status != "rejected" else None
    return QueueRow(id=queue_id, status=status, created_at=NOW, evidence=evidence)


class FakeStore:
    def __init__(self, *rows: QueueRow) -> None:
        self.rows = {r.id: r for r in rows}
        self.entries: dict[int, RegistryEntry] = {}

    async def pending(self, limit: int) -> list[QueueRow]:
        waiting = [r for r in self.rows.values() if r.status == "pending"]
        return sorted(waiting, key=lambda r: (r.created_at, r.id))[:limit]

    async def counts(self) -> dict[str, int]:
        statuses = [r.status for r in self.rows.values()]
        return {status: statuses.count(status) for status in ("approved", "rejected")}

    async def get(self, queue_id: int) -> QueueRow | None:
        return self.rows.get(queue_id)

    async def taken_ids(self) -> set[str]:
        return {entry.id for entry in self.entries.values()}

    async def approve(self, queue_id: int, entry: RegistryEntry) -> bool:
        current = self.rows.get(queue_id)
        if current is None or current.status != "pending":
            return False
        self.rows[queue_id] = current.model_copy(update={"status": "approved"})
        self.entries[queue_id] = entry
        return True

    async def reject(self, queue_id: int) -> bool:
        current = self.rows.get(queue_id)
        if current is None or current.status != "pending":
            return False
        self.rows[queue_id] = current.model_copy(update={"status": "rejected", "evidence": None})
        return True


class Reloads:
    def __init__(self, works: bool = True) -> None:
        self.works = works
        self.calls = 0

    async def __call__(self) -> bool:
        self.calls += 1
        return self.works


async def nobody(text: str) -> str | None:
    """A story owner for tests about other things: no entry tells any story."""
    return None


class Clock:
    def __init__(self) -> None:
        self.now = NOW.timestamp()

    def __call__(self) -> float:
        return self.now


def console(
    store: FakeStore,
    reload: Reloads | None = None,
    *,
    token: str = TOKEN,
    clock: Clock | None = None,
) -> TestClient:
    app = FastAPI()
    tick = clock or Clock()
    guard = LoginGuard(clock=tick)
    app.include_router(
        build_router(reload or Reloads(), store, story_owner=nobody, guard=guard, clock=tick)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(admin_token=SecretStr(token))
    return TestClient(app, follow_redirects=False)


def signed_in(client: TestClient, now: float | None = None) -> dict[str, str]:
    value = session_cookie(TOKEN, NOW.timestamp() if now is None else now)
    return {"Cookie": f"{COOKIE}={value}"}


def approve_form(**changes: object) -> dict[str, object]:
    form: dict[str, object] = {
        "name": "Help Ahmed rebuild",
        "cause": "disaster",
        "story_text": STORY,
        "payee": ["official"],
        "verified_by": "A volunteer vetter compared this GoFundMe page with the organiser's posts.",
        "verified_source_url": CAMPAIGN,
    }
    return form | changes


def text_of(html: str) -> str:
    return unescape(re.sub(r"<[^>]+>", " ", html))


@pytest.fixture
def logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    caplog.set_level(logging.INFO, logger="amanah")
    yield caplog


ROUTES = [
    ("get", "/vetter"),
    ("get", "/vetter/login"),
    ("post", "/vetter/login"),
    ("get", "/vetter/1"),
    ("post", "/vetter/1/approve"),
    ("post", "/vetter/1/reject"),
]


@pytest.mark.parametrize("token", ["", "x" * 31], ids=["unset", "31 characters"])
def test_4_without_a_long_enough_token_every_route_is_not_found(token: str) -> None:
    client = console(FakeStore(row()), token=token)

    for method, path in ROUTES:
        assert client.request(method, path).status_code == 404, path


def test_5_the_right_token_sets_a_signed_strict_cookie(logs: pytest.LogCaptureFixture) -> None:
    client = console(FakeStore(row()))

    response = client.post("/vetter/login", data={"token": TOKEN})

    assert response.status_code == 303 and response.headers["location"] == "/vetter"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/vetter"):
        assert flag.lower() in cookie.lower(), flag
    assert TOKEN not in cookie
    assert "Max-Age=28800" in cookie
    assert "vetter login ok" in [r.getMessage() for r in logs.records]


def test_6_wrong_tokens_then_a_lockout_even_for_the_right_token() -> None:
    clock = Clock()
    client = console(FakeStore(row()), clock=clock)

    first = client.post("/vetter/login", data={"token": "wrong"})
    assert first.status_code == 401 and "That token is not right." in first.text
    for _ in range(LOCK_AFTER - 1):
        client.post("/vetter/login", data={"token": "wrong"})

    locked = client.post("/vetter/login", data={"token": TOKEN})
    assert locked.status_code == 429 and COOKIE not in locked.headers.get("set-cookie", "")
    assert "Try again in 15 minutes." in locked.text
    clock.now += 14 * 60
    assert client.post("/vetter/login", data={"token": TOKEN}).status_code == 429
    clock.now += 61
    assert client.post("/vetter/login", data={"token": TOKEN}).status_code == 303


def test_the_lockout_counts_failures_per_address_only() -> None:
    clock = Clock()
    guard = LoginGuard(clock=clock)
    for _ in range(LOCK_AFTER):
        guard.failed("one")

    assert guard.locked("one") and not guard.locked("two")


@pytest.mark.parametrize(
    "cookie",
    [
        None,
        f"{int(NOW.timestamp()) + 3600}.{'0' * 64}",
        session_cookie(TOKEN, NOW.timestamp() - 8 * 60 * 60 - 1),
        session_cookie("another-token-that-is-also-forty-chars-x", NOW.timestamp()),
        "not-a-cookie",
    ],
    ids=["none", "forged", "expired", "other token", "garbage"],
)
def test_7_without_a_good_cookie_every_page_goes_to_the_login(cookie: str | None) -> None:
    client = console(FakeStore(row()))
    headers = {"Cookie": f"{COOKIE}={cookie}"} if cookie else {}

    for method, path in [("get", "/vetter"), ("get", "/vetter/1")]:
        response = client.request(method, path, headers=headers)
        assert (response.status_code, response.headers["location"]) == (303, "/vetter/login")
    for path in ("/vetter/1/approve", "/vetter/1/reject"):
        response = client.post(path, data=approve_form(), headers=headers)
        assert (response.status_code, response.headers["location"]) == (303, "/vetter/login")


def test_the_queue_lists_pending_rows_oldest_first_with_the_counts() -> None:
    older = QueueRow(id=2, status="pending", created_at=NOW.replace(day=11), evidence=candidate())
    store = FakeStore(row(1), older, row(3, status="approved"), row(4, status="rejected"))
    client = console(store)

    page = text_of(client.get("/vetter", headers=signed_in(client)).text)

    assert "1 approved" in page and "1 rejected" in page
    assert page.index("11 December 2026") < page.index("12 December 2026")
    assert "gofundme" in page and "example-x" in page and "Help Ahmed rebuild" in page
    assert "2 payment details" in page


def test_the_item_page_shows_the_details_and_the_e60_line() -> None:
    client = console(FakeStore(row()))

    html = client.get("/vetter/1", headers=signed_in(client)).text

    assert (
        f'<a href="{CAMPAIGN}" target="_blank" rel="noopener noreferrer">' in html
        and "<iframe" not in html
    )
    assert "/result/aB3dE5fG7hJ9kL1m" in html
    assert "Tick a payment detail only if you found it on the campaign page itself." in html
    assert PAYPAL in html and BANK in html and "Ahmed&#39;s family lost their home" in html
    official = re.search(r'<input type="checkbox" name="payee" value="official"[^>]*>', html)
    assert official and "checked" in official[0] and "required" in official[0]
    for value in ("0", "1"):
        box = re.search(rf'<input type="checkbox" name="payee" value="{value}"[^>]*>', html)
        assert box and "checked" not in box[0], value


def test_reject_is_quieter_than_approve() -> None:
    """Reject deletes the campaign's details, so only Approve is the filled button."""
    client = console(FakeStore(row()))

    html = client.get("/vetter/1", headers=signed_in(client)).text

    assert re.findall(r'<button class="([^"]+)" type="submit">([^<]+)</button>', html) == [
        ("button", "Approve and use in checks"),
        ("link-button", "Reject and delete its details"),
    ]


def test_16_approving_with_the_defaults_stores_only_the_campaign_page() -> None:
    """E60: the appeal may be the copy, so its payees are never stored unless ticked."""
    store = FakeStore(row())
    client = console(store)

    response = client.post("/vetter/1/approve", data=approve_form(), headers=signed_in(client))

    assert response.status_code == 303
    assert store.entries[1].payees == (CAMPAIGN,)


def test_approving_stores_a_vet_entry_and_reloads_the_checks(
    logs: pytest.LogCaptureFixture,
) -> None:
    store, reload = FakeStore(row()), Reloads()
    client = console(store, reload)
    form = approve_form(payee=["official", "0"])

    response = client.post("/vetter/1/approve", data=form, headers=signed_in(client))

    assert (response.status_code, response.headers["location"]) == (303, "/vetter?note=approved")
    entry = store.entries[1]
    assert entry.id == "vet-disaster-help-ahmed-rebuild"
    assert entry.payees == (CAMPAIGN, PAYPAL)
    assert str(entry.official_url) == CAMPAIGN and entry.sample is False and entry.images == ()
    assert entry.story_text == STORY and entry.cause == "disaster"
    assert reload.calls == 1
    queue = client.get("/vetter?note=approved", headers=signed_in(client)).text
    assert "Approved. Checks use it now." in queue
    assert "vetter approved 1 as vet-disaster-help-ahmed-rebuild" in [
        r.getMessage() for r in logs.records
    ]


def test_a_taken_id_gets_a_number() -> None:
    store = FakeStore(row(1), row(2, campaign_key="gofundme:example-y"))
    client = console(store)

    for queue_id in (1, 2):
        client.post(f"/vetter/{queue_id}/approve", data=approve_form(), headers=signed_in(client))

    assert [store.entries[1].id, store.entries[2].id] == [
        "vet-disaster-help-ahmed-rebuild",
        "vet-disaster-help-ahmed-rebuild-2",
    ]


def test_the_id_is_free_of_the_file_entries_too() -> None:
    files = {entry.id for entry in load_registry()}

    assert vetter.free_id("vet-medical-x", files | {"vet-medical-x"}) == "vet-medical-x-2"
    assert vetter.slug("  Help Ahmed's Family!! ") == "help-ahmed-s-family"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"verified_by": "A volunteer vetter compared this page with the posts"},
            "ending in a full stop",
        ),
        ({"name": "A fake fundraiser"}, "Remove words that accuse anyone."),
        ({"story_text": STORY[:149]}, "at least 150 characters"),
        ({"payee": ["official", "paypal.me/example-other"]}, "Tick only payment details"),
        ({"payee": ["0"]}, "The campaign page must stay ticked."),
        ({"name": "Hi"}, "3 to 120 characters"),
        ({"cause": "politics"}, "Pick one of the causes."),
        ({"verified_source_url": "ftp://example.org/x"}, "http:// or https://"),
    ],
    ids=[
        "no full stop",
        "banned word",
        "short story",
        "typed payee",
        "unticked page",
        "short name",
        "unknown cause",
        "bad source",
    ],
)
def test_8_a_bad_approval_is_refused_and_the_row_stays_pending(
    changes: dict[str, object], message: str
) -> None:
    store, reload = FakeStore(row()), Reloads()
    client = console(store, reload)

    response = client.post(
        "/vetter/1/approve", data=approve_form(**changes), headers=signed_in(client)
    )

    assert response.status_code == 422 and message in text_of(response.text)
    assert store.rows[1].status == "pending" and not store.entries and reload.calls == 0


def test_a_refused_form_keeps_what_the_vetter_typed_and_ticked() -> None:
    client = console(FakeStore(row()))
    form = approve_form(name="Hi", payee=["official", "1"])

    html = client.post("/vetter/1/approve", data=form, headers=signed_in(client)).text

    assert 'value="Hi"' in html
    box = re.search(r'<input type="checkbox" name="payee" value="1"[^>]*>', html)
    assert box and "checked" in box[0]


def test_9_a_second_decision_says_already_decided_and_stores_once() -> None:
    store = FakeStore(row(1), row(2, status="rejected"))
    client = console(store)
    headers = signed_in(client)

    client.post("/vetter/1/approve", data=approve_form(), headers=headers)
    again = client.post("/vetter/1/approve", data=approve_form(), headers=headers)
    rejected = client.post("/vetter/2/approve", data=approve_form(), headers=headers)
    reject_after = client.post("/vetter/1/reject", headers=headers)

    for response in (again, rejected, reject_after):
        assert response.status_code == 409 and "Already decided." in response.text
    assert list(store.entries) == [1]


def test_10_reject_clears_the_evidence(logs: pytest.LogCaptureFixture) -> None:
    store = FakeStore(row())
    client = console(store)

    response = client.post("/vetter/1/reject", headers=signed_in(client))

    assert (response.status_code, response.headers["location"]) == (303, "/vetter?note=rejected")
    assert store.rows[1].status == "rejected" and store.rows[1].evidence is None
    assert "vetter rejected 1" in [r.getMessage() for r in logs.records]


def test_13_a_failed_reload_keeps_the_approval_and_says_to_restart(
    logs: pytest.LogCaptureFixture,
) -> None:
    store = FakeStore(row())
    client = console(store, Reloads(works=False))

    response = client.post("/vetter/1/approve", data=approve_form(), headers=signed_in(client))

    assert response.headers["location"] == "/vetter?note=not_reloaded"
    assert 1 in store.entries
    page = client.get(response.headers["location"], headers=signed_in(client)).text
    assert "Approved, but the checks did not reload. Restart the app to use it." in page
    errors = [r.getMessage() for r in logs.records if r.levelno == logging.ERROR]
    assert errors == ["vetter approved 1 but the checks did not reload"]


def test_an_unknown_note_shows_nothing_and_is_never_echoed() -> None:
    client = console(FakeStore(row()))

    page = client.get("/vetter?note=%3Cb%3Eapproved", headers=signed_in(client)).text

    assert "<b>approved" not in page and "Checks use it now." not in page


def test_an_unknown_item_is_not_found() -> None:
    client = console(FakeStore(row()))

    assert client.get("/vetter/9", headers=signed_in(client)).status_code == 404


def test_14_logs_hold_no_token_story_payee_or_address(logs: pytest.LogCaptureFixture) -> None:
    store = FakeStore(row(1), row(2, campaign_key="gofundme:example-y"))
    client = console(store, Reloads(works=False))
    client.post("/vetter/login", data={"token": "wrong"})
    client.post("/vetter/login", data={"token": TOKEN})
    client.post(
        "/vetter/1/approve",
        data=approve_form(payee=["official", "0", "1"]),
        headers=signed_in(client),
    )
    client.post("/vetter/2/reject", headers=signed_in(client))

    text = "\n".join(r.getMessage() for r in logs.records)
    assert text
    for secret in (TOKEN, "wrong", STORY[:30], PAYPAL, BANK, "testclient", "Ahmed"):
        assert secret not in text, secret


def test_15_every_vetter_page_string_passes_the_banned_word_test() -> None:
    clock = Clock()
    store = FakeStore(row(1), row(2), row(3, status="rejected"))
    client = console(store, Reloads(works=False), clock=clock)
    headers = signed_in(client)
    pages = [
        client.get("/vetter/login").text,
        client.post("/vetter/login", data={"token": "wrong"}).text,
        client.get("/vetter", headers=headers).text,
        client.get("/vetter/1", headers=headers).text,
        client.get("/vetter/3", headers=headers).text,
        client.post("/vetter/1/approve", data=approve_form(name="Hi"), headers=headers).text,
        client.post("/vetter/3/approve", data=approve_form(), headers=headers).text,
    ]
    for note in ("approved", "not_reloaded", "rejected"):
        pages.append(client.get(f"/vetter?note={note}", headers=headers).text)
    for _ in range(LOCK_AFTER):
        client.post("/vetter/login", data={"token": "wrong"})
    pages.append(client.post("/vetter/login", data={"token": "wrong"}).text)
    words = "\n".join(text_of(page) for page in pages)

    assert not BANNED_WORDS.search(words)
    assert "Too many tries" in words and "Already decided." in words
    assert not BANNED_WORDS.search(" ".join(vetter.NOTES.values()))


def test_the_pages_load_nothing_from_another_host() -> None:
    client = console(FakeStore(row()))
    html = client.get("/vetter/1", headers=signed_in(client)).text

    sources = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert all(s.startswith(("/", "data:")) or s == CAMPAIGN for s in sources)
    assert "<script" not in html


class CampaignHttp:
    """A stub for the link check: every page answers, so the links are known and live."""

    async def fetch_public(self, url: str) -> FetchResult:
        page = b"<html><head><title>Help Ahmed rebuild</title></head><body>Story</body></html>"
        return FetchResult(200, url, (url,), page)


DONE_APPEAL = f"{STORY} Give at {CAMPAIGN} or {PAYPAL}"


def done_console() -> tuple[LiveDeps, FakeStore, TestClient]:
    """The console wired as main.py wires it: real checks on the files, a fake store."""
    settings = Settings(llm_api_key=SecretStr(""), admin_token=SecretStr(TOKEN))
    files = load_registry()
    build = partial(build_deps, settings, http=CampaignHttp())
    live = LiveDeps(build(files), build)
    store = FakeStore()

    async def reload() -> bool:
        await live.swap(Registry([*files, *store.entries.values()]))
        return True

    app = FastAPI()
    app.include_router(build_router(reload, store, story_owner=live.story_owner, clock=Clock()))
    app.dependency_overrides[get_settings] = lambda: settings
    return live, store, TestClient(app, follow_redirects=False)


def queue_done_appeal(live: LiveDeps, store: FakeStore, *queue_ids: int) -> Candidate:
    before = asyncio.run(live.check(Appeal(text=DONE_APPEAL, channel=Channel.WEB)))
    found = vetter_candidate(before, Channel.WEB, example=False, public_id="aB3dE5fG7hJ9kL1m")
    assert before.code is VerdictCode.NO_MATCH and found is not None
    for queue_id in queue_ids:
        store.rows[queue_id] = QueueRow(
            id=queue_id, status="pending", created_at=NOW, evidence=found
        )
    return found


MATCHED = (VerdictCode.VERIFIED_MATCH, VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL)


def test_11_done_an_approved_appeal_matches_on_the_next_check_with_no_restart() -> None:
    """The done test, with a fake store; test_vetter_db.py runs it on Postgres."""
    live, store, client = done_console()
    found = queue_done_appeal(live, store, 1)
    ticked = ["official", *(str(n) for n in range(len(found.payees)))]
    form = approve_form(story_text=found.story_text, payee=ticked)
    response = client.post("/vetter/1/approve", data=form, headers=signed_in(client))
    assert response.headers["location"] == "/vetter?note=approved"

    after = asyncio.run(live.check(Appeal(text=DONE_APPEAL, channel=Channel.WEB)))

    assert after.code in MATCHED
    assert after.entry is not None and after.entry.id.startswith("vet-")


def test_17_a_story_an_entry_already_tells_is_refused_and_that_entry_keeps_matching() -> None:
    """Two entries telling one story would turn the real fundraiser's matches into no match."""
    live, store, client = done_console()
    found = queue_done_appeal(live, store, 1, 2, 3)
    flood = load_registry().get("gfm-disaster-flood-fund-2026")
    assert flood is not None
    headers = signed_in(client)
    ticked = ["official", "0", "1"]

    first = client.post(
        "/vetter/1/approve",
        data=approve_form(story_text=found.story_text, payee=ticked),
        headers=headers,
    )
    copies_row = client.post(
        "/vetter/2/approve",
        data=approve_form(name="Help Ahmed again", story_text=found.story_text),
        headers=headers,
    )
    copies_file = client.post(
        "/vetter/3/approve", data=approve_form(story_text=flood.story_text), headers=headers
    )
    after = asyncio.run(live.check(Appeal(text=DONE_APPEAL, channel=Channel.WEB)))

    assert first.status_code == 303
    assert copies_row.status_code == 422
    assert (
        "This story already matches Help Ahmed rebuild. If this page copies it, reject it."
        in text_of(copies_row.text)
    )
    assert copies_file.status_code == 422
    assert f"This story already matches {flood.name}." in text_of(copies_file.text)
    assert list(store.entries) == [1]
    assert store.rows[2].status == store.rows[3].status == "pending"
    assert after.code in MATCHED
    assert after.entry is not None and after.entry.id == store.entries[1].id


class TakenStore(FakeStore):
    """Another approval took the entry id between the free_id check and the insert."""

    async def approve(self, queue_id: int, entry: RegistryEntry) -> bool:
        raise IdTaken(entry.id)


def test_an_entry_id_taken_meanwhile_asks_the_vetter_to_try_again() -> None:
    reloads = Reloads()
    client = console(TakenStore(row()), reloads)

    response = client.post("/vetter/1/approve", data=approve_form(), headers=signed_in(client))

    assert response.status_code == 422 and "Try again." in response.text
    assert reloads.calls == 0


def test_a_queued_payee_that_is_the_campaign_page_is_only_the_locked_box() -> None:
    same = QueuedPayee(kind="campaign_url", raw=CAMPAIGN)
    paypal = QueuedPayee(kind="paypal", raw=PAYPAL)
    client = console(FakeStore(row(payees=(same, paypal))))

    html = client.get("/vetter/1", headers=signed_in(client)).text

    assert html.count(f'<span class="detail">{CAMPAIGN}</span>') == 1
    assert 'name="payee" value="0"' not in html and 'name="payee" value="1"' in html


@pytest.mark.parametrize("token", [TOKEN, ""])
def test_every_console_response_asks_search_engines_to_stay_away(token: str) -> None:
    """Login, pages, redirects, refusals and the console-off 404 all carry the header."""
    client = console(FakeStore(row()), token=token)
    responses = [
        client.get("/vetter/login"),
        client.post("/vetter/login", data={"token": "wrong"}),
        client.get("/vetter"),
        client.get("/vetter/1", headers=signed_in(client)),
        client.get("/vetter/99", headers=signed_in(client)),
        client.get("/vetter/not-a-number", headers=signed_in(client)),
    ]

    for response in responses:
        assert response.headers["x-robots-tag"] == "noindex, nofollow", response.url
    if not token:
        assert {r.status_code for r in responses} == {404}
