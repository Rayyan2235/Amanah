"""Try every key for real and say which parts of Amanah work.

Run from the repo root: uv run python -m scripts.check_setup
It makes the tables in the database if they are missing, sends Claude one short made up appeal
and asks Twilio about the account. It sends no WhatsApp message and never shows a value.
"""

import asyncio
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.extract.llm import build_llm_extractor
from app.jobs.twilio import RestTwilio, TwilioError
from app.pipeline import settle
from app.registry.vetter import MIN_TOKEN
from app.shared.config import CLIP_MODEL_SHA256, Settings, get_settings
from app.shared.db import connect, create_schema
from scripts.fetch_clip_model import sha256

BUDGET_S = 30.0
APPEAL = "Please help one family with rent. Send your gift to https://example.org/demo/rent today."
WHATSAPP_NUMBER = re.compile(r"whatsapp:\+\d{8,15}")


class NotReady(Exception):
    """What to change, in words that are safe to show."""


@dataclass(frozen=True)
class Part:
    name: str
    gives: str
    settings: tuple[str, ...]
    check: Callable[[Settings], Awaitable[None]]


async def photo_model(settings: Settings) -> None:
    path = settings.clip_model_path
    if not path.is_file() or sha256(path) != CLIP_MODEL_SHA256:
        raise NotReady("Run: uv run python -m scripts.fetch_clip_model")


async def claude(settings: Settings) -> None:
    extract = build_llm_extractor(settings, BUDGET_S)
    if extract is None:
        raise NotReady("LLM_API_KEY is empty.")
    await extract(APPEAL, ())


async def database(settings: Settings) -> None:
    async with await connect(settings) as conn:
        await create_schema(conn)
        await conn.execute("select count(*) from check_result")


async def console(settings: Settings) -> None:
    if len(settings.require("admin_token")) < MIN_TOKEN:
        raise NotReady(f"ADMIN_TOKEN needs at least {MIN_TOKEN} characters.")


async def whatsapp(settings: Settings) -> None:
    if not WHATSAPP_NUMBER.fullmatch(settings.require("twilio_whatsapp_from")):
        raise NotReady("TWILIO_WHATSAPP_FROM must look like whatsapp:+14155238886.")
    if not settings.public_base_url.startswith("https://"):
        raise NotReady("PUBLIC_BASE_URL must be the app's public https address.")
    try:
        await RestTwilio(settings).check_account()
    except TwilioError as error:
        raise NotReady(f"{error}. 401 means the account SID or the token is wrong.") from error


PARTS = (
    Part("Photo matching", "edited photos are compared by what they show", (), photo_model),
    Part("Claude", "screenshots are read", ("llm_api_key",), claude),
    Part("Database", "results are saved and counted", ("database_url",), database),
    Part(
        "Vetter console",
        "volunteers can approve campaigns",
        ("admin_token", "database_url"),
        console,
    ),
    Part(
        "WhatsApp",
        "appeals can be forwarded to Amanah",
        (
            "twilio_account_sid",
            "twilio_auth_token",
            "twilio_whatsapp_from",
            "sender_hash_salt",
            "database_url",
            "public_base_url",
        ),
        whatsapp,
    ),
)


def is_set(settings: Settings, name: str) -> bool:
    value = getattr(settings, name)
    return bool(value if isinstance(value, str) else value.get_secret_value())


async def report(part: Part, settings: Settings) -> tuple[bool, str]:
    empty = [name.upper() for name in part.settings if not is_set(settings, name)]
    if empty:
        return False, f"OFF    {part.name}: add {', '.join(empty)}"
    outcome = await settle(part.check(settings), BUDGET_S)
    if outcome is None:
        return True, f"WORKS  {part.name}: {part.gives}"
    # Another error's message can quote a key or an address, so only its type is shown.
    detail = str(outcome) if isinstance(outcome, NotReady) else type(outcome).__name__
    return False, f"FAILS  {part.name}: {detail}"


async def run(settings: Settings, parts: tuple[Part, ...] = PARTS) -> int:
    reports = [await report(part, settings) for part in parts]
    for _, line in reports:
        sys.stdout.write(line + "\n")
    if settings.public_base_url:
        address = settings.public_base_url.rstrip("/")
        sys.stdout.write(f"In Twilio's sandbox settings, set the webhook to {address}/whatsapp\n")
    return 0 if all(works for works, _ in reports) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(run(get_settings()), loop_factory=asyncio.SelectorEventLoop))
