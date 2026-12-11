"""Plan section 6.7 tests 9 to 15: the WhatsApp worker against a fake Twilio and a fake store."""

import asyncio
import io
import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import pytest
from PIL import Image

from app.checks.signals import CheckName, Outcome, Signal
from app.extract.schema import Extracted
from app.give.router import GENERAL_FALLBACK
from app.jobs.twilio import TwilioError
from app.jobs.worker import Job, Worker, start
from app.pipeline import Appeal, Channel, CheckResult, LiveDeps, build_deps
from app.registry.loader import Registry, load_registry
from app.registry.models import RegistryEntry
from app.shared.config import Settings
from app.verdict import GiveKind, VerdictCode, decide, render
from app.verdict.rules import Decision, GiveTarget, MatchSource, Reason, ReasonKey
from app.verdict.templates import REASON_TEXT, WHATSAPP_REPLIES, to_whatsapp_text

pytestmark = pytest.mark.anyio

NUMBER = "whatsapp:+447700900123"
TEXT = "Please help the family. paypal.me/example-copier-1"
MEDIA_URL = "https://media.example/Accounts/AC0/Messages/MM0/Media/ME{}"
GIVE_URL = "https://www.launchgood.com/campaign/example_surgery_fund"
LONGEST_ENTRY: RegistryEntry = max(load_registry(), key=lambda entry: len(entry.model_dump_json()))


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(out, format="PNG")
    return out.getvalue()


def copy_result() -> CheckResult:
    """Rule table case 1: the photo matches a verified fundraiser, the payee does not."""
    entry_id = LONGEST_ENTRY.id
    signals = (
        Signal(check=CheckName.IMAGE, outcome=Outcome.MATCHED, reason="t", entry_id=entry_id),
        Signal(check=CheckName.STORY, outcome=Outcome.NOT_MATCHED, reason="t"),
        Signal(
            check=CheckName.PAYEE,
            outcome=Outcome.NOT_MATCHED,
            reason="t",
            entry_id=entry_id,
            evidence={"appeal_payee_display": "paypal.me/example-copier-1"},
        ),
        Signal(check=CheckName.LINK, outcome=Outcome.NOT_MATCHED, reason="t"),
        Signal(check=CheckName.CHARITY, outcome=Outcome.NO_INPUT, reason="t"),
    )
    decision = decide(signals)
    assert decision.code is VerdictCode.COPY_DIFFERENT_PAYEE
    wording = render(
        decision,
        entry=LONGEST_ENTRY,
        give_kind=GiveKind.ORIGINAL_PAGE,
        give_detail="launchgood.com",
        checked_on=date(2026, 12, 10),
    )
    return CheckResult(
        code=decision.code,
        wording=wording,
        signals=signals,
        entry=LONGEST_ENTRY,
        give_url=GIVE_URL,
        give_kind=GiveKind.ORIGINAL_PAGE,
        give_detail="launchgood.com",
        extracted=Extracted(text=TEXT),
        extractor="regex",
        ms_taken=10,
        checked_on=date(2026, 12, 10),
    )


@dataclass
class FakeTwilio:
    download_fails_at: int | None = None
    download_sleeps_s: float = 0.0
    send_failures: list[TwilioError] = field(default_factory=list[TwilioError])
    downloaded: list[str] = field(default_factory=list[str])
    sent: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    deleted: list[str] = field(default_factory=list[str])

    async def download_media(self, url: str) -> bytes:
        self.downloaded.append(url)
        await asyncio.sleep(self.download_sleeps_s)
        if len(self.downloaded) == self.download_fails_at:
            raise TwilioError(404)
        return png()

    async def send_message(self, to: str, body: str) -> None:
        if self.send_failures:
            raise self.send_failures.pop(0)
        self.sent.append((to, body))

    async def delete_message(self, message_sid: str) -> None:
        self.deleted.append(message_sid)


@dataclass
class FakeJobs:
    queued: list[Job] = field(default_factory=list[Job])
    cut: list[Job] = field(default_factory=list[Job])
    ended: dict[int, tuple[str, str | None, dict[str, Any]]] = field(
        default_factory=dict[int, tuple[str, str | None, dict[str, Any]]]
    )

    async def take(self) -> Job | None:
        return self.queued.pop(0) if self.queued else None

    async def finish(
        self, job_id: int, status: Literal["done", "failed"], error: str | None
    ) -> None:
        self.ended[job_id] = (status, error, {})

    async def cut_off(self) -> list[Job]:
        return self.cut


@dataclass
class FakePipeline:
    result: CheckResult = field(default_factory=copy_result)
    appeals: list[Appeal] = field(default_factory=list[Appeal])

    async def __call__(self, appeal: Appeal) -> CheckResult:
        self.appeals.append(appeal)
        for path in appeal.image_paths:
            assert Path(path).read_bytes() == png()
        return self.result


async def saved(result: CheckResult, channel: Channel) -> str:
    return "aB3dE5fG7hJ9kL1m"


def job(images: int = 1, job_id: int = 1) -> Job:
    media = [{"url": MEDIA_URL.format(i), "content_type": "image/png"} for i in range(images)]
    return Job(job_id, f"SM000{job_id}", {"reply_to": NUMBER, "text": TEXT, "media": media})


def fallback(key: str) -> str:
    return WHATSAPP_REPLIES[key].format(give=GENERAL_FALLBACK.url)


def worker(twilio: FakeTwilio, jobs: FakeJobs, check: FakePipeline, **kw: float) -> Worker:
    return Worker(jobs, twilio, check, saved, retry_delay_s=0, **kw)


async def test_9_a_job_gets_its_card_and_ends_done_with_nothing_kept() -> None:
    twilio, jobs, check = FakeTwilio(), FakeJobs(queued=[job(images=2)]), FakePipeline()

    assert await worker(twilio, jobs, check).run_one()

    (appeal,) = check.appeals
    assert (appeal.text, appeal.channel, len(appeal.image_paths)) == (TEXT, Channel.WHATSAPP, 2)
    assert twilio.sent == [(NUMBER, to_whatsapp_text(check.result.wording, GIVE_URL))]
    assert twilio.deleted == ["SM0001"]
    assert jobs.ended == {1: ("done", None, {})}
    assert not Path(appeal.image_paths[0]).parent.exists()
    assert not await worker(twilio, jobs, check).run_one()


async def test_9b_the_card_is_sent_when_saving_the_result_fails() -> None:
    twilio, jobs, check = FakeTwilio(), FakeJobs(queued=[job()]), FakePipeline()

    async def save_fails(result: CheckResult, channel: Channel) -> str:
        raise OSError("database down")

    await Worker(jobs, twilio, check, save_fails).run_one()

    assert twilio.sent == [(NUMBER, to_whatsapp_text(check.result.wording, GIVE_URL))]
    assert jobs.ended[1][:2] == ("done", None)


async def test_10_an_unreadable_screenshot_is_never_checked() -> None:
    twilio, jobs, check = FakeTwilio(download_fails_at=2), FakeJobs(queued=[job(2)]), FakePipeline()

    await worker(twilio, jobs, check).run_one()

    assert check.appeals == []
    assert twilio.sent == [(NUMBER, fallback("unreadable"))]
    assert jobs.ended == {1: ("failed", "UnreadableMedia", {})}


async def test_10b_a_download_that_is_not_an_image_is_unreadable() -> None:
    twilio, jobs, check = FakeTwilio(), FakeJobs(queued=[job()]), FakePipeline()

    async def text_not_image(url: str) -> bytes:
        return b"<html>not an image</html>"

    twilio.download_media = text_not_image
    await worker(twilio, jobs, check).run_one()

    assert check.appeals == []
    assert twilio.sent == [(NUMBER, fallback("unreadable"))]


async def test_11_a_job_past_its_budget_gets_the_timeout_reply() -> None:
    twilio, jobs, check = FakeTwilio(download_sleeps_s=1), FakeJobs(queued=[job()]), FakePipeline()

    await worker(twilio, jobs, check, budget_s=0.05).run_one()

    assert check.appeals == []
    assert twilio.sent == [(NUMBER, fallback("timeout"))]
    assert jobs.ended == {1: ("failed", "TimeoutError", {})}


async def test_11b_a_pipeline_error_gets_the_failure_reply() -> None:
    twilio, jobs = FakeTwilio(), FakeJobs(queued=[job()])

    async def broken(appeal: Appeal) -> CheckResult:
        raise RuntimeError("never raised by the real pipeline")

    await Worker(jobs, twilio, broken, saved).run_one()

    assert twilio.sent == [(NUMBER, fallback("failure"))]
    assert jobs.ended == {1: ("failed", "RuntimeError", {})}


async def test_12_a_5xx_send_is_tried_once_more() -> None:
    twilio = FakeTwilio(send_failures=[TwilioError(503)])
    jobs, check = FakeJobs(queued=[job()]), FakePipeline()

    await worker(twilio, jobs, check).run_one()

    assert len(twilio.sent) == 1
    assert jobs.ended == {1: ("done", None, {})}


@pytest.mark.parametrize(
    ("failures", "tries_left"),
    [([TwilioError(503), TwilioError(None)], 0), ([TwilioError(400), TwilioError(400)], 1)],
)
async def test_12b_a_send_that_fails_twice_or_with_a_4xx_ends_failed(
    failures: list[TwilioError], tries_left: int
) -> None:
    twilio = FakeTwilio(send_failures=list(failures))
    jobs, check = FakeJobs(queued=[job()]), FakePipeline()

    await worker(twilio, jobs, check).run_one()

    assert twilio.sent == []
    assert len(twilio.send_failures) == tries_left
    assert jobs.ended == {1: ("failed", "TwilioError", {})}


SCENARIOS = {
    "card": {},
    "unreadable": {"download_fails_at": 1},
    "timeout": {"download_sleeps_s": 1},
    "send fails twice": {"send_failures": [TwilioError(503), TwilioError(503)]},
}


def private_values(twilio: FakeTwilio) -> list[str]:
    replies = [body[:40] for _, body in twilio.sent]
    return ["447700900123", TEXT, "media.example", *replies]


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_13_no_log_line_holds_the_number_the_text_a_media_url_or_the_reply(
    caplog: pytest.LogCaptureFixture, scenario: str
) -> None:
    """E52: every path through the worker, the card and each failure, logs no private value."""
    twilio = FakeTwilio(**SCENARIOS[scenario])
    jobs, check = FakeJobs(queued=[job()]), FakePipeline()
    caplog.set_level(logging.DEBUG)

    await worker(twilio, jobs, check, budget_s=0.05).run_one()

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "SM0001" in logged
    for private in private_values(twilio):
        assert private not in logged


async def test_13b_recovering_a_cut_off_job_logs_no_private_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    twilio = FakeTwilio()
    caplog.set_level(logging.DEBUG)

    await worker(twilio, FakeJobs(cut=[job()]), FakePipeline()).recover()

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "SM0001" in logged
    for private in private_values(twilio):
        assert private not in logged


async def test_14_jobs_a_restart_cut_off_get_the_failure_reply() -> None:
    twilio, check = FakeTwilio(), FakePipeline()
    jobs = FakeJobs(cut=[job(job_id=1), job(job_id=2)])

    await worker(twilio, jobs, check).recover()

    assert twilio.sent == [(NUMBER, fallback("failure"))] * 2
    assert jobs.ended == {1: ("failed", "Interrupted", {}), 2: ("failed", "Interrupted", {})}
    assert check.appeals == []


LONG = "x" * 100
LONGEST_REASONS = sorted(REASON_TEXT, key=lambda key: len(REASON_TEXT[key]))[-3:]
EVERY_PARAM = {
    "appeal_payee_display": LONG,
    "worst_domain": LONG,
    "lookalike_of": LONG,
    "charity": LONG,
    "register": "Charity Commission register for England and Wales",
    "number": "1234567",
    "website": LONG,
    "pct": "100",
    "check": CheckName.CHARITY.value,
    "campaign": LONG,
}


@pytest.mark.parametrize("code", list(VerdictCode))
@pytest.mark.parametrize("kind", list(GiveKind))
def test_15_every_card_fits_in_one_whatsapp_message(code: VerdictCode, kind: GiveKind) -> None:
    decision = Decision(
        code=code,
        entry_id=LONGEST_ENTRY.id,
        source=MatchSource.PHOTO,
        reasons=tuple(Reason(key=ReasonKey(key), params=EVERY_PARAM) for key in LONGEST_REASONS),
        give_target=GiveTarget.ORIGINAL_PAGE,
        charity_website=LONG,
    )
    wording = render(
        decision,
        entry=LONGEST_ENTRY,
        give_kind=kind,
        give_detail=LONG,
        checked_on=date(2026, 12, 30),
    )
    text = to_whatsapp_text(wording, "https://" + "x" * 200)
    assert len(text) <= 1600


async def test_without_its_settings_no_worker_starts() -> None:
    settings = Settings(public_base_url="")
    deps = build_deps(settings, Registry(()))
    assert await start(settings, LiveDeps(deps, lambda registry: deps)) == ([], None)


async def test_a_job_that_raises_does_not_stop_the_loop() -> None:
    twilio, check = FakeTwilio(), FakePipeline()
    broken = Job(1, "SM0001", {"text": TEXT, "media": []})
    jobs = FakeJobs(queued=[broken, job(job_id=2)])
    loop = asyncio.create_task(worker(twilio, jobs, check).loop(asyncio.Event()))
    while 2 not in jobs.ended:
        await asyncio.sleep(0.01)
    loop.cancel()
    assert jobs.ended[2][:2] == ("done", None)
