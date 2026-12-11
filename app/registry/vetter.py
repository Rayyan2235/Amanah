"""T5.1: unmatched campaign pages waiting for a volunteer vetter (planner A section 8).

The registry sits below the pipeline, so the pipeline decides what is a candidate and this module
only stores it. Pending and approved live in vetter_queue, never on the entry: an approved entry is
an ordinary RegistryEntry, kept in the row's entry column so a reseed of the files keeps it.
"""

import asyncio
import hashlib
import hmac
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, LiteralString, Protocol

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.registry.loader import RegistryError, check_entry, load_registry
from app.registry.models import RegistryEntry
from app.shared.address import visitor_address
from app.shared.banned import BANNED_WORDS
from app.shared.config import MissingSecretError, Settings, get_settings
from app.shared.db import Connection, DatabaseError, UniqueViolation, connect
from app.shared.logging import get_logger
from app.shared.web import TEMPLATES_DIR, shell_context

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


# The console (planner A section 8): one shared ADMIN_TOKEN, a signed cookie, plain forms.

MIN_TOKEN = 32
COOKIE = "amanah_vetter"
SESSION_S = 8 * 60 * 60
LOCK_AFTER = 10
LOCK_S = 15 * 60
QUEUE_PAGE = 50
MIN_STORY = 150
DECIDED_BY = "vetter console"
OFFICIAL = "official"
CAUSES = ("disaster", "local", "gaza", "sudan", "yemen", "syria", "medical")
NOT_RIGHT = "That token is not right."
LOCKED = "Too many tries from this address. Try again in 15 minutes."
ALREADY = "Already decided."
NOTES = {
    "approved": "Approved. Checks use it now.",
    "not_reloaded": "Approved, but the checks did not reload. Restart the app to use it.",
    "rejected": "Rejected. Its details are deleted.",
}

# Rebuilds the checks with the approved entries; True when they use them (main.py passes it).
Reload = Callable[[], Awaitable[bool]]
# The name of the entry whose story a text already matches, or None (main.py passes it).
StoryOwner = Callable[[str], Awaitable[str | None]]
Clock = Callable[[], float]
SettingsDep = Annotated[Settings, Depends(get_settings)]

templates = Jinja2Templates(
    directory=[Path(__file__).with_name("templates"), TEMPLATES_DIR],
    context_processors=[shell_context],
)


class QueueRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime
    evidence: Candidate | None
    """None once rejected: its evidence is cleared."""


class IdTaken(Exception):
    """Another approval stored this entry id first."""


class VetterStore(Protocol):
    async def pending(self, limit: int) -> list[QueueRow]: ...

    async def counts(self) -> dict[str, int]: ...

    async def get(self, queue_id: int) -> QueueRow | None: ...

    async def taken_ids(self) -> set[str]: ...

    async def approve(self, queue_id: int, entry: RegistryEntry) -> bool:
        """False when the row is no longer pending. Raises IdTaken when the id is stored."""
        ...

    async def reject(self, queue_id: int) -> bool:
        """False when the row is no longer pending."""
        ...


def _queue_row(row: dict[str, Any]) -> QueueRow:
    evidence = row["evidence"]
    return QueueRow(
        id=row["id"],
        status=row["status"],
        created_at=row["created_at"],
        evidence=Candidate.model_validate(evidence) if evidence else None,
    )


class PostgresVetterStore:
    async def pending(self, limit: int) -> list[QueueRow]:
        async with await connect() as conn:
            cursor = await conn.execute(
                "select id, status, created_at, evidence from vetter_queue"
                " where status = 'pending' order by created_at, id limit %s",
                (limit,),
            )
            return [_queue_row(row) for row in await cursor.fetchall()]

    async def counts(self) -> dict[str, int]:
        async with await connect() as conn:
            cursor = await conn.execute(
                "select status, count(*) as n from vetter_queue"
                " where status in ('approved', 'rejected') group by status"
            )
            counted = {row["status"]: int(row["n"]) for row in await cursor.fetchall()}
        return {status: counted.get(status, 0) for status in ("approved", "rejected")}

    async def get(self, queue_id: int) -> QueueRow | None:
        async with await connect() as conn:
            cursor = await conn.execute(
                "select id, status, created_at, evidence from vetter_queue where id = %s",
                (queue_id,),
            )
            row = await cursor.fetchone()
        return None if row is None else _queue_row(row)

    async def taken_ids(self) -> set[str]:
        async with await connect() as conn:
            cursor = await conn.execute(
                "select entry_id from vetter_queue where entry_id is not null"
            )
            return {row["entry_id"] for row in await cursor.fetchall()}

    async def approve(self, queue_id: int, entry: RegistryEntry) -> bool:
        try:
            return await self._decide(
                "update vetter_queue set status = 'approved', decided_at = now(),"
                " decided_by = %s, entry_id = %s, entry = %s::jsonb"
                " where id = %s and status = 'pending' returning id",
                (DECIDED_BY, entry.id, entry.model_dump_json(), queue_id),
            )
        except UniqueViolation as taken:
            raise IdTaken(entry.id) from taken

    async def reject(self, queue_id: int) -> bool:
        """A rejected appeal's text and payment details have no further use, so they go."""
        return await self._decide(
            "update vetter_queue set status = 'rejected', decided_at = now(), decided_by = %s,"
            " evidence = '{}'::jsonb where id = %s and status = 'pending' returning id",
            (DECIDED_BY, queue_id),
        )

    async def _decide(self, query: LiteralString, params: tuple[object, ...]) -> bool:
        async with await connect() as conn:
            cursor = await conn.execute(query, params)
            decided = await cursor.fetchone() is not None
            await conn.commit()
        return decided


class LoginGuard:
    """LOCK_AFTER wrong tokens from one address within LOCK_S refuse it for LOCK_S.

    Kept in memory only, keyed by a SHA-256 of the address, never the address itself.
    """

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}

    def locked(self, key: str) -> bool:
        now = self._clock()
        self._forget(now)
        return self._locked_until.get(key, 0.0) > now

    def failed(self, key: str) -> None:
        now = self._clock()
        self._forget(now)
        times = self._failures.setdefault(key, deque())
        times.append(now)
        if len(times) >= LOCK_AFTER:
            self._locked_until[key] = now + LOCK_S
            del self._failures[key]

    def _forget(self, now: float) -> None:
        for key, times in list(self._failures.items()):
            while times and times[0] <= now - LOCK_S:
                times.popleft()
            if not times:
                del self._failures[key]
        for key, until in list(self._locked_until.items()):
            if until <= now:
                del self._locked_until[key]


def _signature(token: str, expires: int) -> str:
    return hmac.new(token.encode(), str(expires).encode(), hashlib.sha256).hexdigest()


def session_cookie(token: str, now: float) -> str:
    """ "{expires}.{signature}": the token never sits in the browser, and a new token logs
    everyone out."""
    expires = int(now) + SESSION_S
    return f"{expires}.{_signature(token, expires)}"


def is_signed_in(cookie: str | None, token: str, now: float) -> bool:
    expires, _, signature = (cookie or "").partition(".")
    if not expires.isdigit():
        return False
    good = hmac.compare_digest(signature.encode(), _signature(token, int(expires)).encode())
    return good and int(expires) > now


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].strip("-") or "entry"


def free_id(wanted: str, taken: set[str]) -> str:
    entry_id, n = wanted, 1
    while entry_id in taken:
        n += 1
        entry_id = f"{wanted}-{n}"
    return entry_id


class ApproveForm(BaseModel):
    name: str = ""
    cause: str = ""
    story_text: str = ""
    payee: tuple[str, ...] = ()
    verified_by: str = ""
    verified_source_url: str = ""


def approve_errors(form: ApproveForm, candidate: Candidate) -> list[str]:
    """The approve form's rules. A vetter confirms details; it never types a new payee."""
    allowed = {OFFICIAL, *(str(n) for n in range(len(candidate.payees)))}
    checks = [
        (3 <= len(form.name.strip()) <= 120, "Give the fundraiser a name of 3 to 120 characters."),
        (form.cause in CAUSES, "Pick one of the causes."),
        (
            MIN_STORY <= len(form.story_text.strip()) <= STORY_LIMIT,
            (
                "Paste a story of at least 150 characters and at most 4,000, so the story check"
                " can match it."
            ),
        ),
        (OFFICIAL in form.payee, "The campaign page must stay ticked."),
        (set(form.payee) <= allowed, "Tick only payment details from this appeal."),
        (
            20 <= len(form.verified_by.strip()) <= 300 and form.verified_by.strip().endswith("."),
            (
                "Say who verified it and how in one sentence of 20 to 300 characters, ending in"
                " a full stop."
            ),
        ),
        (
            form.verified_source_url.startswith(("http://", "https://")),
            "The source link must start with http:// or https://.",
        ),
        (
            not any(
                BANNED_WORDS.search(text) for text in (form.name, form.story_text, form.verified_by)
            ),
            "Remove words that accuse anyone. Entry text reaches donors.",
        ),
    ]
    return [message for ok, message in checks if not ok]


def build_entry(form: ApproveForm, candidate: Candidate, taken: set[str]) -> RegistryEntry:
    ticked = [candidate.payees[int(v)].raw for v in form.payee if v != OFFICIAL]
    entry = RegistryEntry.model_validate(
        {
            "id": free_id(f"vet-{form.cause}-{slug(form.name)}", taken),
            "name": form.name.strip(),
            "cause": form.cause,
            "story_text": form.story_text.strip(),
            "official_url": candidate.official_url,
            "payees": tuple(dict.fromkeys((candidate.official_url, *ticked))),
            "verified_by": form.verified_by.strip(),
            "verified_source_url": form.verified_source_url,
            "images": (),
            "sample": False,
        }
    )
    check_entry(entry)
    return entry


def _day(moment: datetime) -> str:
    utc = moment.astimezone(UTC)
    return f"{utc.day} {utc:%B %Y}"


templates.env.filters["day"] = _day


def _page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, status_code=status)


NOINDEX = {"X-Robots-Tag": "noindex, nofollow"}


class _NoIndexRoute(APIRoute):
    """Every console response asks search engines to stay away, errors included: a 404 from
    the console being off and a 422 from a bad path would otherwise lose a header set on the
    page."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def noindex(request: Request) -> Response:
            try:
                response = await handler(request)
            except HTTPException as error:
                headers = {**(error.headers or {}), **NOINDEX}
                raise HTTPException(error.status_code, error.detail, headers) from error
            except RequestValidationError as error:
                response = await request_validation_exception_handler(request, error)
            response.headers.update(NOINDEX)
            return response

        return noindex


def _console_on(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    """The console is off, every route a 404, unless ADMIN_TOKEN is long enough."""
    if len(settings.admin_token.get_secret_value()) < MIN_TOKEN:
        raise HTTPException(status_code=404)


def _address_key(request: Request, settings: Settings) -> str:
    peer = request.client.host if request.client else None
    forwarded = request.headers.get("x-forwarded-for")
    address = visitor_address(forwarded, peer, settings.trusted_proxy_hops)
    return hashlib.sha256(address.encode()).hexdigest()


def _to_login() -> RedirectResponse:
    return RedirectResponse("/vetter/login", status_code=303)


def build_router(
    reload: Reload,
    store: VetterStore | None = None,
    *,
    story_owner: StoryOwner,
    guard: LoginGuard | None = None,
    clock: Clock = time.time,
) -> APIRouter:
    """The /vetter routes. main.py passes reload and story_owner, so the registry layer never
    builds checks."""
    queue = store or PostgresVetterStore()
    logins = guard or LoginGuard()
    router = APIRouter(
        prefix="/vetter", dependencies=[Depends(_console_on)], route_class=_NoIndexRoute
    )

    def signed_in(request: Request, settings: Settings) -> bool:
        token = settings.admin_token.get_secret_value()
        return is_signed_in(request.cookies.get(COOKIE), token, clock())

    @router.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request) -> HTMLResponse:
        return _page(request, "vetter_login.html")

    @router.post("/login", response_class=HTMLResponse)
    async def login(
        request: Request, settings: SettingsDep, token: Annotated[str, Form()] = ""
    ) -> Response:
        key = _address_key(request, settings)
        if logins.locked(key):
            _LOG.warning("vetter login refused")
            return _page(request, "vetter_login.html", 429, error=LOCKED)
        expected = settings.admin_token.get_secret_value()
        if not hmac.compare_digest(token.encode(), expected.encode()):
            logins.failed(key)
            _LOG.warning("vetter login refused")
            return _page(request, "vetter_login.html", 401, error=NOT_RIGHT)
        _LOG.info("vetter login ok")
        response = RedirectResponse("/vetter", status_code=303)
        response.set_cookie(
            COOKIE,
            session_cookie(expected, clock()),
            max_age=SESSION_S,
            path="/vetter",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return response

    @router.get("", response_class=HTMLResponse)
    async def queue_page(request: Request, settings: SettingsDep, note: str = "") -> Response:
        if not signed_in(request, settings):
            return _to_login()
        rows = await queue.pending(QUEUE_PAGE)
        counts = await queue.counts()
        return _page(request, "vetter_queue.html", rows=rows, counts=counts, note=NOTES.get(note))

    async def pending_row(queue_id: int) -> QueueRow:
        row = await queue.get(queue_id)
        if row is None:
            raise HTTPException(status_code=404)
        return row

    def decided(request: Request, row: QueueRow, status: int = 409) -> HTMLResponse:
        return _page(request, "vetter_decided.html", status, row=row, message=ALREADY)

    def item(
        request: Request,
        row: QueueRow,
        form: ApproveForm | None = None,
        errors: tuple[str, ...] = (),
    ) -> HTMLResponse:
        if row.status != "pending" or row.evidence is None:
            return decided(request, row, 200)
        shown = form or ApproveForm(
            name=row.evidence.page_title or "",
            story_text=row.evidence.story_text,
            payee=(OFFICIAL,),
            verified_source_url=row.evidence.official_url,
        )
        status = 422 if errors else 200
        return _page(
            request,
            "vetter_item.html",
            status,
            row=row,
            c=row.evidence,
            form=shown,
            errors=errors,
            causes=CAUSES,
            official=OFFICIAL,
        )

    @router.get("/{queue_id}", response_class=HTMLResponse)
    async def item_page(request: Request, settings: SettingsDep, queue_id: int) -> Response:
        if not signed_in(request, settings):
            return _to_login()
        return item(request, await pending_row(queue_id))

    @router.post("/{queue_id}/approve", response_class=HTMLResponse)
    async def approve(
        request: Request,
        settings: SettingsDep,
        queue_id: int,
        name: Annotated[str, Form()] = "",
        cause: Annotated[str, Form()] = "",
        story_text: Annotated[str, Form()] = "",
        payee: Annotated[list[str] | None, Form()] = None,
        verified_by: Annotated[str, Form()] = "",
        verified_source_url: Annotated[str, Form()] = "",
    ) -> Response:
        if not signed_in(request, settings):
            return _to_login()
        row = await pending_row(queue_id)
        form = ApproveForm(
            name=name,
            cause=cause,
            story_text=story_text,
            payee=tuple(payee or ()),
            verified_by=verified_by,
            verified_source_url=verified_source_url,
        )
        if row.status != "pending" or row.evidence is None:
            return decided(request, row)
        errors = approve_errors(form, row.evidence)
        owner = None if errors else await story_owner(form.story_text)
        if owner is not None:
            errors = [f"This story already matches {owner}. If this page copies it, reject it."]
        entry: RegistryEntry | None = None
        if not errors:
            taken = {e.id for e in load_registry()} | await queue.taken_ids()
            try:
                entry = build_entry(form, row.evidence, taken)
            except (ValidationError, RegistryError):
                errors = ["These details do not make a valid entry. Check the source link."]
        if entry is None:
            return item(request, row, form, tuple(errors))
        try:
            stored = await queue.approve(queue_id, entry)
        except IdTaken:
            return item(request, row, form, ("Try again.",))
        if not stored:
            return decided(request, await pending_row(queue_id))
        _LOG.info("vetter approved %s as %s", queue_id, entry.id)
        if await reload():
            return RedirectResponse("/vetter?note=approved", status_code=303)
        _LOG.error("vetter approved %s but the checks did not reload", queue_id)
        return RedirectResponse("/vetter?note=not_reloaded", status_code=303)

    @router.post("/{queue_id}/reject", response_class=HTMLResponse)
    async def reject(request: Request, settings: SettingsDep, queue_id: int) -> Response:
        if not signed_in(request, settings):
            return _to_login()
        if not await queue.reject(queue_id):
            return decided(request, await pending_row(queue_id))
        _LOG.info("vetter rejected %s", queue_id)
        return RedirectResponse("/vetter?note=rejected", status_code=303)

    return router
