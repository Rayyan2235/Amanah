"""Amanah's real /whatsapp route and worker, with a fake Twilio and an in-memory job table.

Started by `verify.py launch-whatsapp`, never by hand:

    python whatsapp_app.py <run-dir> <port>

The webhook, its signature check, the quick replies, the worker and the pipeline are the app's
own. Only the outside services are swapped, because a local run has no Twilio account and no
Postgres (E36):

* Settings are built here with a fresh random auth token, salt and account sid for each run,
  and database_url on a .invalid host that never resolves, so the run cannot reach a real
  database. Every database call is swapped for the in-memory job table below anyway; the URL is
  only set because the webhook stays off without one.
* Each job the webhook saves is appended to <run-dir>/jobs.jsonl.
* Each message the worker sends is appended to <run-dir>/sent.jsonl instead of going to Twilio.

The real phone path (Twilio's sandbox, a real number) is not covered here; see the feature file.
"""

import asyncio
import json
import secrets
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI

from app.intake import ratelimit, whatsapp
from app.jobs.worker import Job, Worker
from app.pipeline import CheckResult, build_deps, check_appeal
from app.registry.loader import load_registry
from app.shared.config import Settings, get_settings


def append(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record) + "\n")


class MemoryJobs:
    """The job table, in memory, with each insert also written to jobs.jsonl as evidence."""

    def __init__(self, log: Path) -> None:
        self._log = log
        self._queued: list[Job] = []
        self._seen: set[str] = set()
        self._saved_at: list[tuple[str, float]] = []

    async def insert(
        self, message_sid: str, sender_hash: str, payload: dict[str, Any]
    ) -> int | None:
        if message_sid in self._seen:
            return None
        self._seen.add(message_sid)
        job = Job(len(self._seen), message_sid, payload)
        self._queued.append(job)
        self._saved_at.append((sender_hash, monotonic()))
        append(self._log, {"id": job.id, "message_sid": message_sid, "sender_hash": sender_hash})
        return job.id

    async def count_recent(self, sender_hash: str) -> int:
        """The per number rate limit's count, over this run's jobs."""
        since = monotonic() - ratelimit.WINDOW_S
        return sum(1 for who, at in self._saved_at if who == sender_hash and at > since)

    async def take(self) -> Job | None:
        return self._queued.pop(0) if self._queued else None

    async def finish(
        self, job_id: int, status: Literal["done", "failed"], error: str | None
    ) -> None:
        append(self._log, {"id": job_id, "status": status, "error": error})

    async def cut_off(self) -> list[Job]:
        return []


class FakeTwilio:
    """Records what the worker would send; a run has no media to download."""

    def __init__(self, log: Path) -> None:
        self._log = log

    async def download_media(self, url: str) -> bytes:
        raise RuntimeError("the local WhatsApp run sends no media")

    async def send_message(self, to: str, body: str) -> None:
        append(self._log, {"to": to, "body": body})

    async def delete_message(self, message_sid: str) -> None:
        append(self._log, {"deleted": message_sid})


async def keep_result(result: CheckResult, channel: object) -> int:
    return 0


def create_app(run_dir: Path, port: int) -> FastAPI:
    settings = Settings(
        twilio_account_sid="AC" + secrets.token_hex(16),
        twilio_auth_token=secrets.token_hex(16),
        twilio_whatsapp_from="whatsapp:+15550000000",
        sender_hash_salt=secrets.token_hex(16),
        database_url="postgresql://verify.invalid/never-opened",
        llm_api_key="",
        public_base_url=f"http://127.0.0.1:{port}",
    )
    secrets_file = run_dir / "whatsapp.json"
    secrets_file.write_text(
        json.dumps(
            {
                "auth_token": settings.twilio_auth_token.get_secret_value(),
                "account_sid": settings.twilio_account_sid.get_secret_value(),
            }
        ),
        "utf-8",
    )
    jobs = MemoryJobs(run_dir / "jobs.jsonl")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        deps = await asyncio.to_thread(build_deps, settings, load_registry())
        worker = Worker(
            jobs, FakeTwilio(run_dir / "sent.jsonl"), partial(check_appeal, deps=deps), keep_result
        )
        wake = asyncio.Event()
        task = asyncio.create_task(worker.loop(wake))
        app.state.wake_worker = wake.set
        yield
        task.cancel()

    app = FastAPI(title="Amanah WhatsApp, local", lifespan=lifespan)
    app.include_router(whatsapp.router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[whatsapp.job_inserter] = lambda: jobs.insert
    app.dependency_overrides[ratelimit.job_counter] = lambda: jobs.count_recent

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def serve(run_dir: Path, port: int) -> None:
    """Serve like the deploy: no access log, so no client addresses in server.log (E55, E57)."""
    uvicorn.run(create_app(run_dir, port), host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), int(sys.argv[2]))
