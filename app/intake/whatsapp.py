"""POST /whatsapp (T4.1, plan section 6.3): check Twilio's signature, save a job, answer at once.

The real check runs in the worker (app.jobs.worker), which sends the card as a second message.
"""

import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, Response
from twilio.request_validator import RequestValidator

from app.extract.regex import extract_regex
from app.give.router import GENERAL_FALLBACK
from app.intake.ratelimit import LIMIT, JobCounter, job_counter
from app.pipeline import MAX_IMAGES
from app.shared.config import Settings, get_settings
from app.shared.db import DatabaseError, connect
from app.shared.logging import get_logger
from app.verdict.templates import WHATSAPP_REPLIES

IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
MAX_TEXT = 5000
WELCOME_UNDER = 40

JobInsert = Callable[[str, str, dict[str, Any]], Awaitable[int | None]]

router = APIRouter()
_LOG = get_logger(__name__)


async def insert_job(message_sid: str, sender_hash: str, payload: dict[str, Any]) -> int | None:
    """The new job's id, or None when this MessageSid was already saved (a Twilio retry)."""
    async with await connect() as conn:
        cursor = await conn.execute(
            "insert into job (message_sid, sender_hash, payload) values (%s, %s, %s::jsonb)"
            " on conflict (message_sid) do nothing returning id",
            (message_sid, sender_hash, json.dumps(payload)),
        )
        row = await cursor.fetchone()
        await conn.commit()
    return None if row is None else int(row["id"])


def job_inserter() -> JobInsert:
    return insert_job


def sender_hash(form: dict[str, str], salt: str) -> str:
    """A salted hash of the sender's number, for the per number rate limit (section 6.6)."""
    number = form.get("WaId") or form.get("From", "").removeprefix("whatsapp:")
    return hmac.new(salt.encode(), number.lstrip("+").encode(), hashlib.sha256).hexdigest()


@router.post("/whatsapp")
async def whatsapp(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    insert: Annotated[JobInsert, Depends(job_inserter)],
    count_recent: Annotated[JobCounter, Depends(job_counter)],
) -> Response:
    token = settings.twilio_auth_token.get_secret_value()
    salt = settings.sender_hash_salt.get_secret_value()
    sid = settings.twilio_account_sid.get_secret_value()
    database = settings.database_url.get_secret_value()
    if not (token and salt and sid and database and settings.public_base_url):
        return PlainTextResponse(WHATSAPP_REPLIES["off"], status_code=503)

    # Bytes that are not UTF-8 are kept as replacement characters, so the signature fails.
    body_text = (await request.body()).decode(errors="replace")
    form = dict(parse_qsl(body_text, keep_blank_values=True))
    url = settings.public_base_url.rstrip("/") + "/whatsapp"
    if request.url.query:
        url += "?" + request.url.query
    signature = request.headers.get("x-twilio-signature", "")
    if not RequestValidator(token).validate(url, form, signature):
        _LOG.warning("signature refused")
        return Response(status_code=403)

    sender = sender_hash(form, salt)
    if await _over_limit(sender, count_recent):
        _LOG.warning("rate limited (whatsapp)")
        return _twiml(WHATSAPP_REPLIES["rate_limited"])
    media = _media(form)
    body = form.get("Body", "")
    quick = _quick_reply(body, media, settings)
    if quick is not None:
        return _twiml(WHATSAPP_REPLIES[quick])

    message_sid = form.get("MessageSid", "")
    payload = {"reply_to": form.get("From", ""), "text": body[:MAX_TEXT], "media": media}
    try:
        job_id = await insert(message_sid, sender, payload)
    except DatabaseError as error:
        _LOG.error("job not saved for %s after %s", message_sid, type(error).__name__)
        return _twiml(WHATSAPP_REPLIES["failure"].format(give=GENERAL_FALLBACK.url))
    if job_id is None:
        return _twiml(None)
    _LOG.info("job %d queued for %s", job_id, message_sid)
    wake = getattr(request.app.state, "wake_worker", None)
    if wake is not None:
        wake()
    return _twiml(WHATSAPP_REPLIES["checking"])


async def _over_limit(sender: str, count_recent: JobCounter) -> bool:
    """Per number, before any quick reply or job (T4.4). If the count cannot be read the limit
    is skipped: it protects cost, and a donor should not be turned away by our outage."""
    try:
        return await count_recent(sender) >= LIMIT
    except DatabaseError as error:
        _LOG.error("rate limit skipped after %s", type(error).__name__)
        return False


def _media(form: dict[str, str]) -> list[dict[str, str]]:
    count = int(form.get("NumMedia") or 0)
    return [
        {"url": form.get(f"MediaUrl{i}", ""), "content_type": form.get(f"MediaContentType{i}", "")}
        for i in range(count)
    ]


def _quick_reply(body: str, media: list[dict[str, str]], settings: Settings) -> str | None:
    """Answers that need no check, so no job is saved for them.

    Media not on Twilio's own URL for our account is refused like a wrong type: the worker
    sends our credentials with each download, so no other host may ever be queued.
    """
    if len(media) > MAX_IMAGES:
        return "too_many"
    if any(
        item["content_type"] not in IMAGE_TYPES or not settings.is_twilio_media(item["url"])
        for item in media
    ):
        return "wrong_type"
    if media:
        return None
    if not body.strip():
        return "empty"
    extracted = extract_regex(body)
    if len(body.strip()) < WELCOME_UNDER and not (extracted.links or extracted.payees):
        return "welcome"
    return None


def _twiml(message: str | None) -> Response:
    inner = (
        "<Response/>"
        if message is None
        else f"<Response><Message>{escape(message)}</Message></Response>"
    )
    xml = f'<?xml version="1.0" encoding="UTF-8"?>{inner}'
    return Response(content=xml, media_type="application/xml")
