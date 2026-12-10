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
from app.pipeline import MAX_IMAGES
from app.shared.config import Settings, get_settings
from app.shared.db import connect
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
) -> Response:
    token = settings.twilio_auth_token.get_secret_value()
    salt = settings.sender_hash_salt.get_secret_value()
    if not (token and salt and settings.public_base_url):
        return PlainTextResponse(WHATSAPP_REPLIES["off"], status_code=503)

    form = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
    url = settings.public_base_url.rstrip("/") + "/whatsapp"
    if request.url.query:
        url += "?" + request.url.query
    signature = request.headers.get("x-twilio-signature", "")
    if not RequestValidator(token).validate(url, form, signature):
        _LOG.warning("signature refused")
        return Response(status_code=403)

    # T4.4's per number rate limit is called here with sender_hash(form, salt), before any job.
    media = _media(form)
    body = form.get("Body", "")
    quick = _quick_reply(body, media)
    if quick is not None:
        return _twiml(WHATSAPP_REPLIES[quick])

    message_sid = form.get("MessageSid", "")
    payload = {"reply_to": form.get("From", ""), "text": body[:MAX_TEXT], "media": media}
    job_id = await insert(message_sid, sender_hash(form, salt), payload)
    if job_id is None:
        return _twiml(None)
    _LOG.info("job %d queued for %s", job_id, message_sid)
    wake = getattr(request.app.state, "wake_worker", None)
    if wake is not None:
        wake()
    return _twiml(WHATSAPP_REPLIES["checking"])


def _media(form: dict[str, str]) -> list[dict[str, str]]:
    count = int(form.get("NumMedia") or 0)
    return [
        {"url": form.get(f"MediaUrl{i}", ""), "content_type": form.get(f"MediaContentType{i}", "")}
        for i in range(count)
    ]


def _quick_reply(body: str, media: list[dict[str, str]]) -> str | None:
    """Answers that need no check, so no job is saved for them."""
    if len(media) > MAX_IMAGES:
        return "too_many"
    if any(item["content_type"] not in IMAGE_TYPES for item in media):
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
