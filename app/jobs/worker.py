"""The WhatsApp worker (T4.2, plan section 6.4): take a job, check it, send the card.

Every job ends with a reply that has somewhere safe to give, and with its payload wiped: the
phone number and the appeal text live only until the reply is sent (section 6.6).
"""

import asyncio
import contextlib
import json
import secrets
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, Literal, Protocol

from PIL import Image

from app.give.router import GENERAL_FALLBACK
from app.jobs.twilio import RestTwilio, TwilioApi, TwilioError
from app.pipeline import (
    Appeal,
    Channel,
    CheckResult,
    LiveDeps,
    save_check_result,
    settle,
)
from app.shared.config import Settings
from app.shared.db import connect
from app.shared.logging import get_logger
from app.verdict.templates import WHATSAPP_REPLIES, to_whatsapp_text

BUDGET_S = 25.0
# A running job younger than this may still be finishing on the old VM during a redeploy.
CUT_OFF_AFTER_S = BUDGET_S + 30
POLL_S = 2.0
TASKS = 2
_LOG = get_logger(__name__)

CheckCall = Callable[[Appeal], Awaitable[CheckResult]]
SaveCall = Callable[[CheckResult, Channel], Awaitable[str]]


@dataclass(frozen=True)
class Job:
    id: int
    message_sid: str
    payload: dict[str, Any]


class JobStore(Protocol):
    async def take(self) -> Job | None: ...

    async def finish(
        self, job_id: int, status: Literal["done", "failed"], error: str | None
    ) -> None:
        """Set the status and wipe the payload."""
        ...

    async def cut_off(self) -> list[Job]:
        """Jobs a restart cut off, marked failed: running past CUT_OFF_AFTER_S since they were
        taken, or queued for over 10 minutes."""
        ...


class UnreadableMedia(Exception):
    """A screenshot could not be downloaded or opened, so the appeal is not checked (E30)."""


class Worker:
    def __init__(
        self,
        store: JobStore,
        twilio: TwilioApi,
        check: CheckCall,
        save: SaveCall = save_check_result,
        *,
        budget_s: float = BUDGET_S,
        retry_delay_s: float = 2.0,
    ) -> None:
        self._store = store
        self._twilio = twilio
        self._check = check
        self._save = save
        self._budget_s = budget_s
        self._retry_delay_s = retry_delay_s

    async def run_one(self) -> bool:
        """Handle the next queued job; False when there was none to take."""
        job = await settle(self._store.take())
        if isinstance(job, Exception):
            _LOG.error("could not take a job after %s", type(job).__name__)
            return False
        if job is None:
            return False
        await self._handle(job)
        return True

    async def recover(self) -> None:
        """On start up: a job a restart cut off gets the failure reply, not a late check."""
        jobs = await settle(self._store.cut_off())
        if isinstance(jobs, Exception):
            _LOG.error("could not recover jobs after %s", type(jobs).__name__)
            return
        for job in jobs:
            await self._reply_and_finish(job, _fallback("failure"), "Interrupted")

    async def loop(self, wake: asyncio.Event) -> None:
        while True:
            # A job that raised is logged and skipped, so one bad job never stops the loop.
            while (ran := await settle(self.run_one())) is not False:
                if isinstance(ran, Exception):
                    _LOG.error("a job stopped after %s", type(ran).__name__)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), POLL_S)
            wake.clear()

    async def _handle(self, job: Job) -> None:
        folder = Path(tempfile.mkdtemp(prefix="amanah-"))
        try:
            card = await settle(self._card(job, folder), self._budget_s)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if isinstance(card, Exception):
            key = {TimeoutError: "timeout", UnreadableMedia: "unreadable"}.get(
                type(card), "failure"
            )
            await self._reply_and_finish(job, _fallback(key), type(card).__name__)
        else:
            await self._reply_and_finish(job, card, None)

    async def _card(self, job: Job, folder: Path) -> str:
        paths = [await self._download(item["url"], folder) for item in job.payload["media"]]
        appeal = Appeal(
            text=job.payload["text"], image_paths=tuple(paths), channel=Channel.WHATSAPP
        )
        result = await self._check(appeal)
        saved = await settle(self._save(result, Channel.WHATSAPP))
        if isinstance(saved, Exception):
            _LOG.error("job %d result not saved after %s", job.id, type(saved).__name__)
        # The raw give link, not /give/{id}: a link preview would count taps nobody made.
        return to_whatsapp_text(result.wording, result.give_url)

    async def _download(self, url: str, folder: Path) -> str:
        data = await settle(self._twilio.download_media(url))
        if isinstance(data, Exception):
            raise UnreadableMedia(type(data).__name__)
        path = folder / secrets.token_hex(8)
        path.write_bytes(data)
        opened = await settle(asyncio.to_thread(_verify_image, path))
        if isinstance(opened, Exception):
            raise UnreadableMedia(type(opened).__name__)
        return str(path)

    async def _reply_and_finish(self, job: Job, text: str, error: str | None) -> None:
        start = monotonic()
        sent = await self._send(job.payload["reply_to"], text)
        if sent is not None:
            error = error or type(sent).__name__
        deleted = await settle(self._twilio.delete_message(job.message_sid))
        if isinstance(deleted, Exception):
            _LOG.warning("job %d message not deleted after %s", job.id, type(deleted).__name__)
        status: Literal["done", "failed"] = "failed" if error else "done"
        finished = await settle(self._store.finish(job.id, status, error))
        if isinstance(finished, Exception):
            _LOG.error("job %d not marked %s after %s", job.id, status, type(finished).__name__)
        ms = round((monotonic() - start) * 1000)
        _LOG.info("job %d %s for %s, reply in %d ms", job.id, status, job.message_sid, ms)

    async def _send(self, to: str, text: str) -> Exception | None:
        """A connect error or a 5xx is tried once more after a short wait; a 4xx is not."""
        sent = await settle(self._twilio.send_message(to, text))
        if isinstance(sent, TwilioError) and sent.retryable:
            await asyncio.sleep(self._retry_delay_s)
            sent = await settle(self._twilio.send_message(to, text))
        return sent if isinstance(sent, Exception) else None


class PostgresJobs:
    async def take(self) -> Job | None:
        """skip locked: two worker tasks never take the same job."""
        async with await connect() as conn:
            cursor = await conn.execute(
                "update job set status = 'running', attempts = attempts + 1, updated_at = now()"
                " where id = (select id from job where status = 'queued' order by id"
                " for update skip locked limit 1) returning id, message_sid, payload"
            )
            row = await cursor.fetchone()
            await conn.commit()
        return None if row is None else Job(row["id"], row["message_sid"], row["payload"])

    async def finish(
        self, job_id: int, status: Literal["done", "failed"], error: str | None
    ) -> None:
        async with await connect() as conn:
            await conn.execute(
                "update job set status = %s, payload = %s::jsonb, last_error = %s,"
                " updated_at = now() where id = %s",
                (status, json.dumps({}), error, job_id),
            )
            await conn.commit()

    async def cut_off(self) -> list[Job]:
        async with await connect() as conn:
            cursor = await conn.execute(
                "update job set status = 'failed', updated_at = now()"
                " where (status = 'running' and updated_at < now() - make_interval(secs => %s))"
                " or (status = 'queued' and created_at < now() - interval '10 minutes')"
                " returning id, message_sid, payload",
                (CUT_OFF_AFTER_S,),
            )
            rows = await cursor.fetchall()
            await conn.commit()
        return [Job(row["id"], row["message_sid"], row["payload"]) for row in rows]


def whatsapp_ready(settings: Settings) -> bool:
    """Section 6.2: without these the webhook answers 503 and no worker starts."""
    secrets_needed = (
        "twilio_account_sid",
        "twilio_auth_token",
        "twilio_whatsapp_from",
        "sender_hash_salt",
        "database_url",
    )
    has = all(getattr(settings, name).get_secret_value() for name in secrets_needed)
    return has and bool(settings.public_base_url)


async def start(
    settings: Settings, live: LiveDeps
) -> tuple[list[asyncio.Task[None]], Callable[[], None] | None]:
    """Recover cut off jobs, then start the worker tasks; returns them and the wake call.

    live holds the app's one PipelineDeps, shared with the web page, so indexes load once, and
    each job reads its current deps, so a vetter approval reaches WhatsApp checks too.
    Without its settings no worker starts, and the web page keeps working.
    """
    if not whatsapp_ready(settings):
        return [], None
    worker = Worker(PostgresJobs(), RestTwilio(settings), live.check)
    await worker.recover()
    wake = asyncio.Event()
    tasks = [asyncio.create_task(worker.loop(wake)) for _ in range(TASKS)]
    return tasks, wake.set


def _fallback(key: str) -> str:
    return WHATSAPP_REPLIES[key].format(give=GENERAL_FALLBACK.url)


def _verify_image(path: Path) -> None:
    with Image.open(path) as image:
        image.verify()
