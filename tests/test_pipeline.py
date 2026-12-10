"""Planner B section 2.6: the pipeline with fake checks and short budgets."""

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image
from pydantic import SecretStr, ValidationError

from app import pipeline
from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.extract import llm
from app.extract.schema import Extracted
from app.give.router import GENERAL_FALLBACK
from app.pipeline import (
    MAX_IMAGES,
    Appeal,
    Channel,
    CheckResult,
    CheckSet,
    PipelineDeps,
    build_deps,
    charity_not_built,
    check_appeal,
)
from app.registry.loader import Registry
from app.registry.models import RegistryEntry
from app.shared.config import Settings
from app.shared.http import FetchResult
from app.verdict import GiveKind, VerdictCode
from eval.cases import TEST_SET_DIR, load_sample_registry
from eval.run_eval import RecordedHttp

pytestmark = pytest.mark.anyio

IM, ST, PA, LI, CH = (
    CheckName.IMAGE,
    CheckName.STORY,
    CheckName.PAYEE,
    CheckName.LINK,
    CheckName.CHARITY,
)
M, NM, NI, TO = Outcome.MATCHED, Outcome.NOT_MATCHED, Outcome.NO_INPUT, Outcome.TIMED_OUT


def entry(entry_id: str) -> RegistryEntry:
    url = f"https://www.example.org/fundraisers/example-{entry_id}"
    return RegistryEntry.model_validate(
        {
            "id": entry_id,
            "name": f"Example fund {entry_id}",
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": url,
            "payees": (url,),
            "verified_by": "It is a made up entry for tests.",
            "verified_source_url": url,
        }
    )


E1, E2 = entry("e1"), entry("e2")
REGISTRY = Registry([E1, E2])

Check = Callable[[Extracted], Awaitable[Signal]]
PayeeCheck = Callable[[Extracted, RegistryEntry | None], Awaitable[Signal]]


def sig(
    check: CheckName, outcome: Outcome, entry_id: str | None = None, **evidence: EvidenceValue
) -> Signal:
    return Signal(check=check, outcome=outcome, reason="test", entry_id=entry_id, evidence=evidence)


def gives(signal: Signal) -> Check:
    async def check(extracted: Extracted) -> Signal:
        return signal

    return check


def payee_gives(signal: Signal) -> PayeeCheck:
    async def check(extracted: Extracted, matched: RegistryEntry | None) -> Signal:
        return signal

    return check


def sleeps(seconds: float) -> Check:
    async def check(extracted: Extracted) -> Signal:
        await asyncio.sleep(seconds)
        raise AssertionError("the budget should have stopped this check")

    return check


async def raises(extracted: Extracted) -> Signal:
    raise RuntimeError("check failed")


class PayeeSpy:
    def __init__(self, signal: Signal | None = None) -> None:
        self.signal = signal or sig(PA, NI)
        self.entries: list[RegistryEntry | None] = []

    async def __call__(self, extracted: Extracted, matched: RegistryEntry | None) -> Signal:
        self.entries.append(matched)
        return self.signal


def make_deps(
    *,
    image: Check | None = None,
    story: Check | None = None,
    link: Check | None = None,
    charity: Check | None = None,
    payee: PayeeCheck | None = None,
    extract_llm: Callable[[str, tuple[str, ...]], Awaitable[Extracted]] | None = None,
    check_budget_s: float = 8.0,
    total_budget_s: float = 25.0,
    extract_budget_s: float = 8.0,
) -> PipelineDeps:
    checks = CheckSet(
        image=image or gives(sig(IM, NI)),
        story=story or gives(sig(ST, NI)),
        link=link or gives(sig(LI, NI)),
        charity=charity or charity_not_built,
        payee=payee or payee_gives(sig(PA, NI)),
    )
    return PipelineDeps(
        registry=REGISTRY,
        extract_llm=extract_llm,
        checks=checks,
        check_budget_s=check_budget_s,
        total_budget_s=total_budget_s,
        extract_budget_s=extract_budget_s,
        today=lambda: date(2026, 12, 10),
    )


async def run(deps: PipelineDeps, text: str = "Please help.", *images: str) -> CheckResult:
    return await check_appeal(Appeal(text=text, image_paths=images, channel=Channel.EVAL), deps)


def by_check(result: CheckResult) -> dict[CheckName, Signal]:
    return {signal.check: signal for signal in result.signals}


async def reads_text(text: str, image_paths: tuple[str, ...]) -> Extracted:
    return Extracted(text=f"{text} (read by the model)")


async def llm_raises(text: str, image_paths: tuple[str, ...]) -> Extracted:
    raise RuntimeError("model failed")


async def llm_sleeps(text: str, image_paths: tuple[str, ...]) -> Extracted:
    await asyncio.sleep(5)
    raise AssertionError("the budget should have stopped the extractor")


def image_file(tmp_path: Path, name: str = "appeal.jpg") -> str:
    path = tmp_path / name
    path.write_bytes(b"not really a photo")
    return str(path)


async def test_1_copy_with_a_different_payee() -> None:
    deps = make_deps(
        image=gives(sig(IM, M, "e1")),
        payee=payee_gives(sig(PA, NM, "e1", appeal_payee_display="paypal.me/example-copier")),
    )
    result = await run(deps)
    assert result.code is VerdictCode.COPY_DIFFERENT_PAYEE
    assert (result.give_url, result.give_kind) == (str(E1.official_url), GiveKind.ORIGINAL_PAGE)
    assert result.entry == E1


async def test_2_a_slow_link_check_times_out() -> None:
    result = await run(make_deps(link=sleeps(1), check_budget_s=0.05))
    link = by_check(result)[LI]
    assert (link.outcome, link.evidence["error"]) == (TO, "timeout")
    assert result.code not in (
        VerdictCode.VERIFIED_MATCH,
        VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL,
    )


async def test_3_the_total_budget_stops_everything() -> None:
    slow = sleeps(5)

    async def slow_payee(extracted: Extracted, matched: RegistryEntry | None) -> Signal:
        return await slow(extracted)

    deps = make_deps(
        image=slow, story=slow, link=slow, charity=slow, payee=slow_payee, total_budget_s=0.2
    )
    start = time.perf_counter()
    result = await run(deps)
    assert time.perf_counter() - start < 0.5
    assert all(signal.outcome is TO for signal in result.signals)
    assert result.code is VerdictCode.NO_MATCH
    assert result.give_url


async def test_4_a_check_that_raises_is_timed_out() -> None:
    image = by_check(await run(make_deps(image=raises)))[IM]
    assert (image.outcome, image.evidence["error"]) == (TO, "exception")


async def test_5_a_failing_extractor_falls_back_to_regex() -> None:
    assert (await run(make_deps(extract_llm=llm_raises))).extractor == "regex"


async def test_6_a_slow_extractor_falls_back_to_regex() -> None:
    deps = make_deps(extract_llm=llm_sleeps, extract_budget_s=0.05)
    assert (await run(deps)).extractor == "regex"


async def test_7_no_extractor_means_regex() -> None:
    result = await run(make_deps(), "Donate at paypal.me/example-family")
    assert result.extractor == "regex"
    assert result.extracted.payees


async def test_a_working_extractor_wins() -> None:
    result = await run(make_deps(extract_llm=reads_text))
    assert (result.extractor, result.extracted.text) == ("llm", "Please help. (read by the model)")


async def test_8_appeal_images_are_deleted_even_when_a_check_raises(tmp_path: Path) -> None:
    images = (image_file(tmp_path, "a.jpg"), image_file(tmp_path, "b.jpg"))
    await run(make_deps(image=raises), "Please help.", *images)
    assert not any(Path(path).exists() for path in images)


async def test_the_checks_get_the_appeal_images(tmp_path: Path) -> None:
    seen: list[tuple[str, ...]] = []

    async def image(extracted: Extracted) -> Signal:
        seen.append(extracted.image_paths)
        return sig(IM, NI)

    path = image_file(tmp_path)
    await run(make_deps(image=image, extract_llm=reads_text), "Please help.", path)
    assert seen == [(path,)]


async def test_9_five_signals_in_check_order() -> None:
    result = await run(make_deps())
    assert [signal.check for signal in result.signals] == list(CheckName)


async def test_10_payee_is_compared_with_the_matched_entry() -> None:
    spy = PayeeSpy()
    await run(make_deps(image=gives(sig(IM, M, "e1")), payee=spy))
    assert spy.entries == [E1]


async def test_11_conflicting_entries_compare_with_none() -> None:
    spy = PayeeSpy()
    deps = make_deps(image=gives(sig(IM, M, "e1")), story=gives(sig(ST, M, "e2")), payee=spy)
    result = await run(deps)
    assert spy.entries == [None]
    assert result.code is VerdictCode.NO_MATCH


async def test_an_entry_the_registry_does_not_know_compares_with_none() -> None:
    spy = PayeeSpy()
    await run(make_deps(image=gives(sig(IM, M, "e9")), payee=spy))
    assert spy.entries == [None]


async def test_12_a_verdict_error_gives_the_safe_fallback() -> None:
    result = await run(make_deps(image=gives(sig(ST, M, "e1"))))
    assert result.code is VerdictCode.NO_MATCH
    assert (result.give_url, result.give_kind) == (GENERAL_FALLBACK.url, GiveKind.GENERAL_CAMPAIGN)
    assert result.entry is None
    assert [signal.check for signal in result.signals] == list(CheckName)


async def test_13_charity_not_built_still_allows_a_verified_match() -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, M, "e1")))
    result = await run(deps)
    assert by_check(result)[CH].outcome is NI
    assert result.code is VerdictCode.VERIFIED_MATCH


async def test_14_the_clock_sets_the_date_and_footer() -> None:
    result = await run(make_deps())
    assert result.checked_on == date(2026, 12, 10)
    assert "10 December 2026" in result.wording.footer


async def test_15_time_taken_is_measured() -> None:
    assert 0 <= (await run(make_deps())).ms_taken < 1000


async def test_16_build_deps_binds_async_checks_with_no_real_network() -> None:
    calls: list[str] = []

    class SpyHttp(RecordedHttp):
        async def fetch_public(self, url: str) -> FetchResult:
            calls.append(url)
            return await super().fetch_public(url)

    deps = build_deps(
        Settings(), Registry(load_sample_registry()), SpyHttp(), image_dir=TEST_SET_DIR
    )
    bound = vars(deps.checks)
    assert set(bound) == {"image", "story", "link", "charity", "payee"}
    assert all(inspect.iscoroutinefunction(check) for check in bound.values())
    url = "https://my-family-relief.example/"
    await bound["link"](Extracted(text=url, links=(url,)))
    assert calls == [url]


async def test_17_an_unread_screenshot_hides_a_missing_payee(tmp_path: Path) -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, NI, "e1")))
    result = await run(deps, "Please help.", image_file(tmp_path))
    payee = by_check(result)[PA]
    assert (payee.outcome, payee.evidence["error"], payee.entry_id) == (
        TO,
        "image_text_unread",
        "e1",
    )
    assert result.code is VerdictCode.NO_MATCH
    assert result.give_kind is GiveKind.ORIGINAL_PAGE


async def test_18_an_unread_screenshot_keeps_a_different_payee(tmp_path: Path) -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, NM, "e1")))
    result = await run(deps, "Please help.", image_file(tmp_path))
    assert by_check(result)[PA].outcome is NM
    assert result.code is VerdictCode.COPY_DIFFERENT_PAYEE


async def test_19_a_read_screenshot_keeps_the_payee_signal(tmp_path: Path) -> None:
    deps = make_deps(
        image=gives(sig(IM, M, "e1")),
        payee=payee_gives(sig(PA, NI, "e1")),
        extract_llm=reads_text,
    )
    result = await run(deps, "Please help.", image_file(tmp_path))
    assert by_check(result)[PA] == sig(PA, NI, "e1")


async def test_never_raises_and_always_gives_a_link_for_odd_input() -> None:
    result = await run(make_deps(), "\x00" * 10 + "\U0001f600" * 1000)
    assert result.give_url.startswith("https://")


def test_clip_is_bound_exactly_when_an_embedder_is_given() -> None:
    def embed(image: Image.Image) -> NDArray[np.float32]:
        return np.zeros(4, dtype=np.float32)

    deps = make_deps()
    assert (deps.clip_bound, replace(deps, image_embedder=embed).clip_bound) == (False, True)


def test_charity_is_bound_exactly_when_the_stub_is_replaced() -> None:
    deps = make_deps()
    bound = make_deps(charity=gives(sig(CH, NI)))
    assert (deps.charity_bound, bound.charity_bound) == (False, True)


async def test_a_regex_extractor_that_raises_still_checks_the_bare_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(text: str) -> Extracted:
        raise ValueError("regex broke")

    monkeypatch.setattr(pipeline, "extract_regex", broken)
    result = await run(make_deps(), "Please help the family.")
    assert result.extracted == Extracted(text="Please help the family.")
    assert result.extractor == "regex"
    assert result.give_url.startswith("https://")


async def test_a_clock_that_raises_still_gives_the_safe_result() -> None:
    def broken_clock() -> date:
        raise OSError("clock broke")

    deps = replace(make_deps(), today=broken_clock)
    result = await run(deps)
    assert result.code is VerdictCode.NO_MATCH
    assert result.give_url == GENERAL_FALLBACK.url
    assert result.checked_on == pipeline.utc_today()


async def test_t2_6_without_a_key_the_pipeline_reads_appeals_with_regex() -> None:
    registry = Registry(load_sample_registry())
    no_key = build_deps(
        Settings(llm_api_key=SecretStr("")), registry, RecordedHttp(), image_dir=TEST_SET_DIR
    )
    with_key = build_deps(
        Settings(llm_api_key=SecretStr("sk-test")), registry, RecordedHttp(), image_dir=TEST_SET_DIR
    )

    assert no_key.extract_llm is None
    assert with_key.extract_llm is not None
    assert (await run(no_key)).extractor == "regex"


def test_an_appeal_with_more_images_than_the_llm_reads_is_refused_at_the_caller() -> None:
    assert MAX_IMAGES == 3
    Appeal(image_paths=("a", "b", "c"), channel=Channel.WEB)
    with pytest.raises(ValidationError):
        Appeal(image_paths=("a", "b", "c", "d"), channel=Channel.WEB)


def test_the_pipeline_cap_is_the_llm_cap() -> None:
    assert pipeline.MAX_IMAGES is llm.MAX_IMAGES
