"""One door for the web page, the WhatsApp worker and the eval. Planner B section 2 (E26, E30).

Extract, run the checks inside their time budgets, decide, pick where to give, word it.
check_appeal never raises: any surprise becomes a safe NO_MATCH with a give safely link.
"""

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from time import monotonic
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from app.checks.charity import REGISTER_MAX_BYTES, RegisterHttp, check_charity
from app.checks.clip import load_embedder
from app.checks.image import build_image_index, check_image
from app.checks.link import check_link
from app.checks.payee import check_payee
from app.checks.signals import CheckName, LinkFinding, Outcome, Signal
from app.checks.story import MATCH_MIN, build_story_index, check_story, story_scores
from app.extract.llm import MAX_IMAGES, build_llm_extractor
from app.extract.normalize import normalize_payee
from app.extract.regex import extract_regex
from app.extract.schema import Extracted, PayeeKind
from app.give.router import GENERAL_FALLBACK, GiveLink, route
from app.registry.loader import DATA_DIR, DEMO_PREFIX, Registry
from app.registry.models import RegistryEntry
from app.registry.vetter import STORY_LIMIT, Candidate, QueuedPayee, queue_candidate
from app.shared.config import Settings
from app.shared.db import connect, new_public_id
from app.shared.http import HttpClient, PublicHttp
from app.shared.logging import get_logger
from app.verdict import Decision, GiveKind, VerdictCode, Wording, decide, pick_entry, render

LlmExtractor = Callable[[str, tuple[str, ...]], Awaitable[Extracted]]


class ImageEmbedder(Protocol):
    """Turns a photo into a CLIP vector (T1.4)."""

    def __call__(self, image: Image.Image, /) -> NDArray[np.float32]: ...


TextCheck = Callable[[Extracted], Awaitable[Signal]]
PayeeCheck = Callable[[Extracted, RegistryEntry | None], Awaitable[Signal]]

_LOG = get_logger("pipeline")
_STAGE_ONE = (CheckName.IMAGE, CheckName.STORY, CheckName.LINK, CheckName.CHARITY)


class Channel(StrEnum):
    WEB = "web"
    WHATSAPP = "whatsapp"
    EVAL = "eval"


class Appeal(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str = ""
    # The LLM reads at most MAX_IMAGES; an unread screenshot must never count as read (E30), so
    # the caller is refused here. check_appeal itself never raises.
    image_paths: tuple[str, ...] = Field(default=(), max_length=MAX_IMAGES)
    channel: Channel


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: VerdictCode
    wording: Wording
    signals: tuple[Signal, ...]
    entry: RegistryEntry | None
    give_url: str
    give_kind: GiveKind
    give_detail: str
    extracted: Extracted
    extractor: Literal["llm", "regex"]
    ms_taken: int
    checked_on: date


@dataclass(frozen=True)
class CheckSet:
    """Every check is async, so a budget can stop it (E26)."""

    image: TextCheck
    story: TextCheck
    link: TextCheck
    charity: TextCheck
    payee: PayeeCheck


def utc_today() -> date:
    return datetime.now(UTC).date()


@dataclass(frozen=True)
class PipelineDeps:
    registry: Registry
    extract_llm: LlmExtractor | None
    checks: CheckSet
    check_budget_s: float = 8.0
    total_budget_s: float = 25.0
    extract_budget_s: float = 8.0
    today: Callable[[], date] = utc_today
    image_embedder: ImageEmbedder | None = None
    """The CLIP embedder build_deps gives the image check (T1.4); None until it exists."""

    @property
    def clip_bound(self) -> bool:
        """The eval enforces CLIP cases once this is true (E50)."""
        return self.image_embedder is not None

    @property
    def charity_bound(self) -> bool:
        """The eval enforces charity cases once C5 replaces the not-built stub (E50)."""
        return self.checks.charity is not charity_not_built


async def charity_not_built(extracted: Extracted) -> Signal:
    """Cut list item 3: not built means NO_INPUT, not TIMED_OUT (E24)."""
    return Signal(
        check=CheckName.CHARITY, outcome=Outcome.NO_INPUT, reason="charity check not available"
    )


class LiveDeps:
    """The one PipelineDeps the app runs on, swapped whole when the registry changes (T5.1).

    PipelineDeps is frozen and its indexes are built from the registry, so an approved vetter
    entry needs new deps. Readers take current on each call, so a check already running finishes
    on the deps it started with. swap builds off the event loop and sets current in one assignment.
    """

    def __init__(self, current: PipelineDeps, build: Callable[[Registry], PipelineDeps]) -> None:
        self.current = current
        self._build = build
        self._lock = asyncio.Lock()

    async def swap(self, registry: Registry) -> PipelineDeps:
        async with self._lock:
            start = monotonic()
            deps = await asyncio.to_thread(self._build, registry)
            self.current = deps
            ms = round((monotonic() - start) * 1000)
        _LOG.info("registry reloaded %s entries in %s ms", len(registry), ms)
        return deps

    async def check(self, appeal: Appeal) -> CheckResult:
        return await check_appeal(appeal, self.current)

    async def story_owner(self, text: str) -> str | None:
        """The name of the entry whose story this text matches, if any (T5.1 test 17).

        Two entries telling one story leave a check unable to pick, so the real fundraiser's
        appeals would fall to no match. The vetter console refuses such an approval.
        """
        registry = self.current.registry
        scores = await asyncio.to_thread(story_scores, text, build_story_index(tuple(registry)))
        best = max(scores, key=scores.__getitem__, default=None)
        owner = None if best is None or scores[best] < MATCH_MIN else registry.get(best)
        return None if owner is None else owner.name


def build_deps(
    settings: Settings,
    registry: Registry,
    http: HttpClient | None = None,
    *,
    image_dir: Path = DATA_DIR,
) -> PipelineDeps:
    """Run once at start up. image_dir is where the registry's image paths are relative to.

    The LLM extractor is bound when settings has a key. C5 reads the register through its own
    host scoped client with the larger read cap.
    The CLIP embedder joins the image check when the pinned model file is there (T1.4).
    """
    entries = tuple(registry)
    embed = load_embedder(settings.clip_model_path)
    image_index = build_image_index(entries, image_dir, embed)
    story_index = build_story_index(entries)
    client = http or PublicHttp()
    register = RegisterHttp(http or PublicHttp(max_bytes=REGISTER_MAX_BYTES))

    async def image(extracted: Extracted) -> Signal:
        return await asyncio.to_thread(check_image, extracted, image_index, embed)

    async def story(extracted: Extracted) -> Signal:
        return await asyncio.to_thread(check_story, extracted, story_index)

    async def link(extracted: Extracted) -> Signal:
        return await check_link(extracted, entries, client)

    async def payee(extracted: Extracted, entry: RegistryEntry | None) -> Signal:
        return await asyncio.to_thread(check_payee, extracted, entry)

    async def charity(extracted: Extracted) -> Signal:
        return await check_charity(extracted, register)

    checks = CheckSet(image=image, story=story, link=link, charity=charity, payee=payee)
    extract_llm = build_llm_extractor(settings, timeout_s=PipelineDeps.extract_budget_s)
    return PipelineDeps(
        registry=registry, extract_llm=extract_llm, checks=checks, image_embedder=embed
    )


async def check_appeal(appeal: Appeal, deps: PipelineDeps) -> CheckResult:
    start = monotonic()
    deadline = start + deps.total_budget_s

    def budget(limit: float) -> float:
        return max(0.0, min(limit, deadline - monotonic()))

    extracted = Extracted(text=appeal.text, image_paths=appeal.image_paths)
    extractor: Literal["llm", "regex"] = "regex"
    try:
        got = await settle(_extract(appeal, deps, budget(deps.extract_budget_s)))
        if isinstance(got, Exception):
            _LOG.error("extraction failed with %s, checking the bare text", type(got).__name__)
        else:
            extracted, extractor = got
        checked = await settle(_check(appeal, extracted, extractor, deps, budget, start))
        if isinstance(checked, Exception):
            _LOG.error("pipeline fell back to a safe result after %s", type(checked).__name__)
            checked = await _safe_result(extracted, extractor, deps, start)
        result = checked
    finally:
        for path in appeal.image_paths:
            with contextlib.suppress(OSError):
                Path(path).unlink(missing_ok=True)
    _LOG.info("result %s extractor %s ms %d", result.code, result.extractor, result.ms_taken)
    return result


async def save_check_result(result: CheckResult, channel: Channel, *, example: bool = False) -> str:
    """Write one appeal row and one check_result row; return the result's random public id.

    example is True for the web page's example buttons, which the stats page leaves out.
    """
    public_id = new_public_id()
    async with await connect() as conn:
        cursor = await conn.execute(
            "insert into appeal (channel, example) values (%s, %s) returning id",
            (channel.value, example),
        )
        appeal_row = await cursor.fetchone()
        if appeal_row is None:
            raise RuntimeError("the appeal insert returned no id")
        cursor = await conn.execute(
            "insert into check_result"
            " (public_id, appeal_id, signals, verdict, matched_entry_id, give_url, give_kind,"
            " give_detail, ms_taken) values (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s)"
            " returning public_id",
            (
                public_id,
                appeal_row["id"],
                json.dumps([signal.model_dump(mode="json") for signal in result.signals]),
                result.code.value,
                result.entry.id if result.entry else None,
                result.give_url,
                result.give_kind.value,
                result.give_detail,
                result.ms_taken,
            ),
        )
        result_row = await cursor.fetchone()
        candidate = vetter_candidate(result, channel, example=example, public_id=public_id)
        if candidate is not None:
            await queue_candidate(conn, appeal_row["id"], candidate)
        await conn.commit()
    if result_row is None:
        raise RuntimeError("the check_result insert returned no id")
    return str(result_row["public_id"])


def vetter_candidate(
    result: CheckResult, channel: Channel, *, example: bool, public_id: str
) -> Candidate | None:
    """T5.1: an unmatched appeal linking to a campaign page on a known platform waits for a vetter.

    A vetter needs a real page to check against, and an entry's official_url must be a platform
    campaign page, so an appeal with only a bank account or a payment handle is not queued.
    """
    if result.code is not VerdictCode.NO_MATCH or example:
        return None
    if channel not in (Channel.WEB, Channel.WHATSAPP):
        return None
    link = next((signal for signal in result.signals if signal.check is CheckName.LINK), None)
    if link is None or link.evidence.get("finding") != LinkFinding.KNOWN:
        return None
    final_url = link.evidence.get("final_url")
    if not isinstance(final_url, str):
        return None
    page = normalize_payee(final_url)
    on_platform = page.kind is PayeeKind.CAMPAIGN_URL and not page.key.startswith("url:")
    if not on_platform or page.note is not None:
        return None
    title = link.evidence.get("page_title")
    extracted = result.extracted
    return Candidate(
        campaign_key=page.key,
        official_url=final_url,
        page_title=title if isinstance(title, str) else None,
        payees=tuple(QueuedPayee(kind=p.kind.value, raw=p.raw) for p in extracted.payees),
        links=extracted.links,
        story_text=extracted.text[:STORY_LIMIT],
        check_public_id=public_id,
    )


async def _extract(
    appeal: Appeal, deps: PipelineDeps, budget_s: float
) -> tuple[Extracted, Literal["llm", "regex"]]:
    """The LLM when it answers in time with a valid reply, else regex (D7)."""
    if deps.extract_llm is not None:
        reply = await settle(deps.extract_llm(appeal.text, appeal.image_paths), budget_s)
        if isinstance(reply, Extracted):
            return reply.model_copy(update={"image_paths": appeal.image_paths}), "llm"
        _LOG.warning("llm extraction failed with %s, using regex", type(reply).__name__)
    extracted = extract_regex(appeal.text)
    return extracted.model_copy(update={"image_paths": appeal.image_paths}), "regex"


async def _check(
    appeal: Appeal,
    extracted: Extracted,
    extractor: Literal["llm", "regex"],
    deps: PipelineDeps,
    budget: Callable[[float], float],
    start: float,
) -> CheckResult:
    checks = deps.checks
    calls: dict[CheckName, TextCheck] = {
        CheckName.IMAGE: checks.image,
        CheckName.STORY: checks.story,
        CheckName.LINK: checks.link,
        CheckName.CHARITY: checks.charity,
    }
    limit = budget(deps.check_budget_s)
    stage_one = await asyncio.gather(
        *(_run_check(name, _bind(calls[name], extracted), limit) for name in _STAGE_ONE)
    )
    stage_one = _drop_demo_photo_match(stage_one)
    pick = pick_entry(stage_one)
    entry = deps.registry.get(pick.entry_id) if pick.entry_id is not None else None

    async def compare() -> Signal:
        return await checks.payee(extracted, entry)

    payee = await _run_check(CheckName.PAYEE, compare, budget(deps.check_budget_s))
    if appeal.image_paths and extractor == "regex" and payee.outcome is not Outcome.NOT_MATCHED:
        # E30: the payee may sit in screenshot text nobody read, so "no payee" proves nothing.
        payee = Signal(
            check=CheckName.PAYEE,
            outcome=Outcome.TIMED_OUT,
            reason="screenshot text not read",
            entry_id=entry.id if entry else None,
            evidence={"error": "image_text_unread"},
        )
    by_check = {signal.check: signal for signal in (*stage_one, payee)}
    signals = tuple(by_check[name] for name in CheckName)
    decision = decide(signals)
    decided = entry if entry is not None and decision.entry_id == entry.id else None
    link = route(
        target=decision.give_target.value,
        entry=decided,
        charity_website=decision.charity_website,
        cause_text=extracted.cause,
        appeal_text=extracted.text,
        today=deps.today(),
    )
    return _result(decision, signals, decided, link, extracted, extractor, deps.today(), start)


def _drop_demo_photo_match(signals: list[Signal]) -> list[Signal]:
    """A demo entry matches by photo only when its invented story matches too (E64).

    Its picture may be a public photograph, which a genuine appeal can carry as well. The test is
    the demo id, not sample: the eval's made up entries are samples too and must match by photo.
    """
    by_check = {signal.check: signal for signal in signals}
    image, story = by_check[CheckName.IMAGE], by_check[CheckName.STORY]
    demo_match = image.outcome is Outcome.MATCHED and (image.entry_id or "").startswith(DEMO_PREFIX)
    if not demo_match:
        return signals
    if story.outcome is Outcome.MATCHED and story.entry_id == image.entry_id:
        return signals
    dropped = image.model_copy(
        update={
            "outcome": Outcome.NOT_MATCHED,
            "reason": "A photo matches a demo fundraiser, but the story does not.",
            "entry_id": None,
        }
    )
    return [dropped if signal is image else signal for signal in signals]


def _bind(check: TextCheck, extracted: Extracted) -> Callable[[], Awaitable[Signal]]:
    async def call() -> Signal:
        return await check(extracted)

    return call


async def _run_check(
    name: CheckName, call: Callable[[], Awaitable[Signal]], budget_s: float
) -> Signal:
    """A timeout or an error becomes TIMED_OUT. A thread past its budget is left to finish."""
    start = monotonic()
    signal = await settle(call(), budget_s)
    if isinstance(signal, TimeoutError):
        signal = _timed_out(name, "timeout")
    elif isinstance(signal, Exception):
        _LOG.warning("check %s raised %s", name, type(signal).__name__)
        signal = _timed_out(name, "exception")
    _LOG.info("check %s %s ms %d", name, signal.outcome, round((monotonic() - start) * 1000))
    return signal


async def settle[T](call: Awaitable[T], budget_s: float | None = None) -> T | Exception:
    """The value, or the error it raised (TimeoutError past the budget), so nothing escapes.

    Only the error's type is logged: its message can quote the appeal.
    """
    awaited = call if budget_s is None else asyncio.wait_for(call, budget_s)
    (outcome,) = await asyncio.gather(awaited, return_exceptions=True)
    if isinstance(outcome, BaseException) and not isinstance(outcome, Exception):
        raise outcome
    return outcome


def _timed_out(name: CheckName, error: str) -> Signal:
    return Signal(
        check=name,
        outcome=Outcome.TIMED_OUT,
        reason="did not finish in time",
        evidence={"error": error},
    )


async def _safe_result(
    extracted: Extracted, extractor: Literal["llm", "regex"], deps: PipelineDeps, start: float
) -> CheckResult:
    signals = tuple(_timed_out(name, "exception") for name in CheckName)

    async def deps_today() -> date:
        return deps.today()

    today = await settle(deps_today())
    if isinstance(today, Exception):
        today = utc_today()
    return _result(
        decide(signals), signals, None, GENERAL_FALLBACK, extracted, extractor, today, start
    )


def _result(
    decision: Decision,
    signals: tuple[Signal, ...],
    entry: RegistryEntry | None,
    link: GiveLink,
    extracted: Extracted,
    extractor: Literal["llm", "regex"],
    today: date,
    start: float,
) -> CheckResult:
    give_kind = GiveKind(link.kind)
    return CheckResult(
        code=decision.code,
        wording=render(
            decision, entry=entry, give_kind=give_kind, give_detail=link.detail, checked_on=today
        ),
        signals=signals,
        entry=entry,
        give_url=link.url,
        give_kind=give_kind,
        give_detail=link.detail,
        extracted=extracted,
        extractor=extractor,
        ms_taken=round((monotonic() - start) * 1000),
        checked_on=today,
    )
