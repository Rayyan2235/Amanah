"""The web page: paste an appeal, see the card. Spec: planner B section 4 (E09, E20, E28)."""

import base64
import io
import json
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Annotated, Any, Protocol
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.datastructures import UploadFile

from app.checks.signals import CheckName, Signal
from app.give.router import GENERAL_FALLBACK
from app.intake.compare import Piece, payee_rows, shown_address
from app.intake.ratelimit import WebLimiter, web_limiter
from app.intake.story import Story, tell_story
from app.pipeline import (
    MAX_IMAGES,
    Appeal,
    Channel,
    LiveDeps,
    save_check_result,
    settle,
)
from app.registry.loader import DATA_DIR, Registry
from app.registry.models import RegistryEntry
from app.shared.config import MissingSecretError
from app.shared.db import DatabaseError, connect, is_public_id
from app.shared.logging import get_logger
from app.shared.web import STATIC_DIR, TEMPLATES_DIR, public_base, shell_context
from app.verdict import GiveKind, VerdictCode, Wording, decide, render

HERE = Path(__file__).parent
EXAMPLES_DIR = HERE / "examples"
templates = Jinja2Templates(
    directory=[HERE / "templates", TEMPLATES_DIR], context_processors=[shell_context]
)

MAX_TEXT = 5_000
# Plan section 4.8: the 429 line, under the textarea like every other intake error.
RATE_LIMITED = "Too many checks from here in a minute. Please try again shortly."
# Plan 9.8: no verdict, fundraiser, payee or appeal text, so a forwarded link labels nobody.
SHARE_TEXT = "I checked an appeal with Amanah before giving. See the result: {url}"
WHATSAPP_SHARE = "https://wa.me/?text="
# The form holds the line hidden, so htmx can show it on a 429 and keep the pasted text (8.3).
templates.env.globals["rate_limited"] = RATE_LIMITED
# Plan 9.5: the wait the page promises, inside the browser's own timeout for the request.
CHECK_LIMIT_S = 30
REQUEST_TIMEOUT_S = 35
templates.env.globals["check_limit_s"] = CHECK_LIMIT_S
templates.env.globals["request_timeout_ms"] = REQUEST_TIMEOUT_S * 1000
MAX_BYTES = 8 * 1024 * 1024
FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
# The server's refusals. The page refuses in the same words first (plan 9.2); these stay the rule.
TOO_MANY_IMAGES = f"Add up to {MAX_IMAGES} screenshots at a time."
TOO_LARGE = f"That screenshot is over {MAX_BYTES // (1024 * 1024)} MB. Try a smaller one."
WRONG_FORMAT = "We can read JPG, PNG or WebP screenshots."
templates.env.globals.update(
    max_images=MAX_IMAGES,
    max_bytes=MAX_BYTES,
    too_many_images=TOO_MANY_IMAGES,
    too_large=TOO_LARGE,
    wrong_format=WRONG_FORMAT,
)
THUMB_SIDE = 480
THUMB_QUALITY = 70
QUOTE_CHARS = 140
TONES = {
    VerdictCode.COPY_DIFFERENT_PAYEE: "mark",
    VerdictCode.VERIFIED_MATCH: "success",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: "success",
    VerdictCode.REGISTERED_CHARITY: "success",
    VerdictCode.NO_MATCH: "neutral",
}
MATCHES = (
    VerdictCode.COPY_DIFFERENT_PAYEE,
    VerdictCode.VERIFIED_MATCH,
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL,
)

router = APIRouter()
_LOG = get_logger(__name__)


@dataclass(frozen=True)
class Card:
    """What the card shows: a CheckResult plus the public id save_check_result gave it.

    public_id is None when saving failed; the give button then links straight to give_url.
    """

    public_id: str | None
    wording: Wording
    signals: tuple[Signal, ...]
    entry: RegistryEntry | None
    appeal_text: str
    give_url: str


class WebPipeline(Protocol):
    """Set on app.state.pipeline: LivePipeline in the app, a fake in tests."""

    async def check(self, text: str, image_paths: tuple[str, ...], example: bool) -> Card: ...

    async def saved(self, public_id: str) -> Card | None: ...


class LivePipeline:
    def __init__(self, live: LiveDeps) -> None:
        self.live = live

    async def check(self, text: str, image_paths: tuple[str, ...], example: bool) -> Card:
        appeal = Appeal(text=text, image_paths=image_paths, channel=Channel.WEB)
        result = await self.live.check(appeal)
        saved = await settle(save_check_result(result, Channel.WEB, example=example))
        if isinstance(saved, Exception):
            _LOG.error("web result not saved after %s", type(saved).__name__)
        public_id = None if isinstance(saved, Exception) else saved
        return Card(public_id, result.wording, result.signals, result.entry, text, result.give_url)

    async def saved(self, public_id: str) -> Card | None:
        """Re-render a saved result from its signals. The appeal text is never stored."""
        try:
            async with await connect() as conn:
                cursor = await conn.execute(
                    "select signals, matched_entry_id, give_url, give_kind, give_detail, created_at"
                    " from check_result where public_id = %s",
                    (public_id,),
                )
                row = await cursor.fetchone()
        except (DatabaseError, MissingSecretError) as error:
            _LOG.error("saved result not read after %s", type(error).__name__)
            return None
        return None if row is None else saved_card(public_id, row, self.live.current.registry)


def saved_card(public_id: str, row: Mapping[str, Any], registry: Registry) -> Card | None:
    """Re-render a check_result row. Rows saved before give_kind existed get the general label.
    A row whose fundraiser has left the list cannot be worded again, so it is not found."""
    signals = tuple(Signal.model_validate(item) for item in row["signals"])
    entry = registry.get(row["matched_entry_id"] or "")
    if row["give_kind"] is None:
        kind, detail = GiveKind(GENERAL_FALLBACK.kind), GENERAL_FALLBACK.detail
    else:
        kind, detail = GiveKind(row["give_kind"]), row["give_detail"] or ""
    try:
        wording = render(
            decide(signals),
            entry=entry,
            give_kind=kind,
            give_detail=detail,
            checked_on=row["created_at"].astimezone(UTC).date(),
        )
    except ValueError as error:
        _LOG.warning("saved result not worded again: %s", error)
        return None
    return Card(public_id, wording, signals, entry, "", str(row["give_url"]))


class InputError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _registry(request: Request) -> Registry:
    live: LiveDeps = request.app.state.live
    return live.current.registry


def _page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
    registry = _registry(request)
    context["count"] = sum(1 for entry in registry if not entry.sample)
    context["htmx"] = (STATIC_DIR / "htmx.min.js").is_file()
    if name == "index.html":
        context["story"] = _story(registry)
    return templates.TemplateResponse(request, name, context, status_code=status)


def _story(registry: Registry) -> Story | None:
    example = _example_file("copy")
    entry = registry.get(example["image_of"])
    return tell_story(example["text"], entry) if entry else None


@router.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    return _page(request, "index.html")


@router.post("/check", response_class=HTMLResponse)
async def check(
    request: Request,
    limiter: Annotated[WebLimiter, Depends(web_limiter)],
) -> HTMLResponse:
    """The rate limit comes first, before the body is read (plan section 8.3): a refused
    request reads no upload and calls nothing. Example buttons post here too, so they count."""
    partial = request.headers.get("HX-Request") == "true"
    name = "flow.html" if partial else "index.html"
    refused = limiter.hit(request)
    if refused is not None:
        response = _page(request, name, 429, error=RATE_LIMITED, text="")
        response.headers["Retry-After"] = str(refused.retry_after_s)
        return response
    async with request.form() as form:
        return await _check(
            request,
            name,
            public_base(request),
            form.get("text"),
            form.get("example"),
            [item for item in form.getlist("images") if isinstance(item, UploadFile)],
        )


async def _check(
    request: Request,
    name: str,
    base: str,
    text_field: object,
    example_field: object,
    images: list[UploadFile],
) -> HTMLResponse:
    text = text_field if isinstance(text_field, str) else ""
    example = example_field if isinstance(example_field, str) and example_field else None
    folder = Path(tempfile.mkdtemp(prefix="amanah-"))
    try:
        if example:
            text, photos = _example(example, _registry(request))
        else:
            photos = [await _read(upload) for upload in images if upload.filename]
        text = text.strip()
        if not text and not photos:
            raise InputError(422, "Paste a message, a link or a screenshot first.")
        if len(photos) > MAX_IMAGES:
            raise InputError(422, TOO_MANY_IMAGES)
        pipeline: WebPipeline | None = getattr(request.app.state, "pipeline", None)
        if pipeline is None:
            raise InputError(503, "Checking is not switched on yet. Please try again later.")
        truncated = len(text) > MAX_TEXT
        paths = tuple(_save(folder, i, photo) for i, photo in enumerate(photos))
        thumbnail = _thumbnail(photos[0]) if photos else None
        card = await pipeline.check(text[:MAX_TEXT], paths, example=bool(example))
    except InputError as error:
        return _page(request, name, error.status, error=error.message, text=text)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    view = card_view(card, thumbnail, stored=False, truncated=truncated, base=base)
    return _page(request, name, card=view)


@router.get("/result/{public_id}", response_class=HTMLResponse)
async def result(request: Request, public_id: str) -> HTMLResponse:
    """Only a random public id is looked up: a sequential number gets the 404 page (E58)."""
    pipeline: WebPipeline | None = getattr(request.app.state, "pipeline", None)
    card = await pipeline.saved(public_id) if pipeline and is_public_id(public_id) else None
    if card is None:
        return _page(request, "result.html", 404, card=None)
    view = card_view(card, None, stored=True, truncated=False, base=public_base(request))
    return _page(request, "result.html", card=view)


@router.get("/registry-images/{entry_id}/{n}")
async def registry_image(request: Request, entry_id: str, n: int) -> Response:
    """Generated photos of demo entries only (E20, E28); never a path from the request."""
    entry = _registry(request).get(entry_id)
    if entry is None or not entry.sample or not 0 <= n < len(entry.images):
        return Response(status_code=404)
    path = entry.images[n].path
    if path is None:
        return Response(status_code=404)
    return FileResponse(DATA_DIR / path)


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise InputError(413, TOO_LARGE)
    try:
        with Image.open(io.BytesIO(data)) as img:
            known = img.format in FORMATS
            # Opening reads only the header; a cut off file fails here, not in the thumbnail.
            img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        known = False
    if not known:
        raise InputError(415, WRONG_FORMAT)
    return data


def _example_file(name: str) -> dict[str, Any]:
    return json.loads((EXAMPLES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _example(name: str, registry: Registry) -> tuple[str, list[bytes]]:
    if name not in {p.stem for p in EXAMPLES_DIR.glob("*.json")}:
        raise InputError(422, "Paste a message, a link or a screenshot first.")
    example = _example_file(name)
    entry = registry.get(example["image_of"]) if example["image_of"] else None
    image = entry.images[0].path if entry and entry.images else None
    return example["text"], [(DATA_DIR / image).read_bytes()] if image else []


def _save(folder: Path, i: int, data: bytes) -> str:
    with Image.open(io.BytesIO(data)) as img:
        path = folder / f"{i}.{FORMATS[str(img.format)]}"
    path.write_bytes(data)
    return str(path)


def _thumbnail(data: bytes) -> str:
    """Longest side 480 px, JPEG at quality 70, so EXIF such as GPS is dropped. Never stored."""
    with Image.open(io.BytesIO(data)) as img:
        thumb = ImageOps.exif_transpose(img).convert("RGB")
    thumb.thumbnail((THUMB_SIDE, THUMB_SIDE))
    out = io.BytesIO()
    thumb.save(out, "JPEG", quality=THUMB_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def _quote(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= QUOTE_CHARS else text[:QUOTE_CHARS].rsplit(" ", 1)[0] + "…"


def _evidence(signals: tuple[Signal, ...], check: CheckName, key: str) -> object:
    return next((s.evidence.get(key) for s in signals if s.check is check), None)


def _appeal_slip(
    card: Card, thumbnail: str | None, *, stored: bool, verified: str
) -> tuple[dict[str, Any], list[Piece]]:
    """The copied appeal's slip, and the original's payee marked where the two differ."""
    payee = _evidence(card.signals, CheckName.PAYEE, "appeal_payee_display") or _evidence(
        card.signals, CheckName.LINK, "worst_domain"
    )
    pieces, original = [], [(verified, False)]
    if isinstance(payee, str) and payee:
        pieces, original = payee_rows(payee, verified)
    sent = "photo" if _evidence(card.signals, CheckName.IMAGE, "images_checked") else "message"
    slip = {
        "photo": thumbnail,
        "not_stored": f"Your {sent} is not stored." if stored else None,
        "quote": _quote(card.appeal_text),
        "pieces": pieces,
    }
    return slip, original


def card_view(
    card: Card, thumbnail: str | None, *, stored: bool, truncated: bool, base: str
) -> dict[str, Any]:
    entry = card.entry
    view: dict[str, Any] = {
        "id": card.public_id,
        "give_href": f"/give/{card.public_id}" if card.public_id else card.give_url,
        "w": card.wording,
        "tone": TONES[card.wording.code],
        "demo": bool(entry and entry.sample),
        "truncated": truncated,
        "original": None,
    }
    if card.public_id:
        view["share_url"] = f"{base}/result/{card.public_id}"
        text = SHARE_TEXT.format(url=view["share_url"])
        view["whatsapp_href"] = WHATSAPP_SHARE + quote(text, safe="")
    if entry is not None and card.wording.code in MATCHES:
        payee = shown_address(str(entry.official_url))
        # A real fundraiser's photo is never shown (E20), only a demo's own picture.
        has_photo = entry.sample and entry.images and entry.images[0].path
        view["original"] = {
            "photo": f"/registry-images/{entry.id}/0" if has_photo else None,
            "quote": _quote(entry.story_text),
            "name": entry.name,
            "verified_by": entry.verified_by,
            "pieces": [(payee, False)],
        }
        if card.wording.code is VerdictCode.COPY_DIFFERENT_PAYEE:
            view["appeal"], view["original"]["pieces"] = _appeal_slip(
                card, thumbnail, stored=stored, verified=payee
            )
    return view
