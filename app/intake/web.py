"""The web page: paste an appeal, see the card. Spec: planner B section 4 (E09, E20, E28)."""

import base64
import io
import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Protocol
from urllib.parse import urlsplit

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps, UnidentifiedImageError

from app.checks.signals import CheckName, Signal
from app.registry.loader import DATA_DIR, Registry
from app.registry.models import RegistryEntry
from app.verdict import VerdictCode, Wording

HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"
EXAMPLES_DIR = HERE / "examples"
templates = Jinja2Templates(directory=HERE / "templates")

MAX_TEXT = 5_000
MAX_FILES = 3
MAX_BYTES = 8 * 1024 * 1024
FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
THUMB_SIDE = 480
THUMB_QUALITY = 70
QUOTE_CHARS = 140
BANDS = {
    VerdictCode.COPY_DIFFERENT_PAYEE: ("signal", "copy"),
    VerdictCode.VERIFIED_MATCH: ("success", "badge-check"),
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: ("success", "badge-check"),
    VerdictCode.REGISTERED_CHARITY: ("success", "landmark"),
    VerdictCode.NO_MATCH: ("neutral", "search"),
}

router = APIRouter()


@dataclass(frozen=True)
class Card:
    """What the card shows: T3.1's CheckResult plus the id save_check_result gave it."""

    result_id: int
    wording: Wording
    signals: tuple[Signal, ...]
    entry: RegistryEntry | None
    appeal_text: str


class WebPipeline(Protocol):
    """Set on app.state.pipeline. Wraps check_appeal and save_check_result once T3.1 lands."""

    async def check(self, text: str, image_paths: tuple[str, ...]) -> Card: ...

    async def saved(self, result_id: int) -> Card | None: ...


class InputError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _registry(request: Request) -> Registry:
    return request.app.state.registry


def _page(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
    real = sum(1 for entry in _registry(request) if not entry.sample)
    htmx = (STATIC_DIR / "htmx.min.js").is_file()
    return templates.TemplateResponse(
        request, name, {"count": real, "htmx": htmx, **context}, status_code=status
    )


@router.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    return _page(request, "index.html")


@router.post("/check", response_class=HTMLResponse)
async def check(
    request: Request,
    text: Annotated[str, Form()] = "",
    example: Annotated[str | None, Form()] = None,
    images: Annotated[list[UploadFile] | None, File()] = None,
) -> HTMLResponse:
    partial = request.headers.get("HX-Request") == "true"
    folder = Path(tempfile.mkdtemp(prefix="amanah-"))
    try:
        if example:
            text, photos = _example(example, _registry(request))
        else:
            photos = [await _read(upload) for upload in images or () if upload.filename]
        text = text.strip()
        if not text and not photos:
            raise InputError(422, "Paste a message, a link or a screenshot first.")
        if len(photos) > MAX_FILES:
            raise InputError(422, "Add up to 3 screenshots at a time.")
        pipeline: WebPipeline | None = getattr(request.app.state, "pipeline", None)
        if pipeline is None:
            raise InputError(503, "Checking is not switched on yet. Please try again later.")
        truncated = len(text) > MAX_TEXT
        paths = tuple(_save(folder, i, photo) for i, photo in enumerate(photos))
        thumbnail = _thumbnail(photos[0]) if photos else None
        card = await pipeline.check(text[:MAX_TEXT], paths)
    except InputError as error:
        name = "check_form.html" if partial else "index.html"
        return _page(request, name, error.status, error=error.message, text=text)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    view = card_view(card, thumbnail=thumbnail, stored=False, truncated=truncated)
    return _page(request, "card.html" if partial else "index.html", card=view)


@router.get("/result/{result_id}", response_class=HTMLResponse)
async def result(request: Request, result_id: int) -> HTMLResponse:
    pipeline: WebPipeline | None = getattr(request.app.state, "pipeline", None)
    card = await pipeline.saved(result_id) if pipeline else None
    if card is None:
        return _page(request, "result.html", 404, card=None)
    return _page(request, "result.html", card=card_view(card, None, stored=True, truncated=False))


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
        raise InputError(413, "That screenshot is over 8 MB. Try a smaller one.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            known = img.format in FORMATS
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        known = False
    if not known:
        raise InputError(415, "We can read JPG, PNG or WebP screenshots.")
    return data


def _example(name: str, registry: Registry) -> tuple[str, list[bytes]]:
    path = EXAMPLES_DIR / f"{name}.json"
    if name not in {p.stem for p in EXAMPLES_DIR.glob("*.json")}:
        raise InputError(422, "Paste a message, a link or a screenshot first.")
    example = json.loads(path.read_text(encoding="utf-8"))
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


def card_view(
    card: Card, thumbnail: str | None, *, stored: bool, truncated: bool
) -> dict[str, Any]:
    band, icon = BANDS[card.wording.code]
    entry = card.entry
    view: dict[str, Any] = {
        "id": card.result_id,
        "w": card.wording,
        "band": band,
        "icon": icon,
        "demo": bool(entry and entry.sample),
        "truncated": truncated,
        "compare": None,
    }
    if card.wording.code is VerdictCode.COPY_DIFFERENT_PAYEE and entry is not None:
        had_photo = bool(_evidence(card.signals, CheckName.IMAGE, "images_checked"))
        payee = _evidence(card.signals, CheckName.PAYEE, "appeal_payee_display") or _evidence(
            card.signals, CheckName.LINK, "worst_domain"
        )
        official = urlsplit(str(entry.official_url))
        photo = entry.sample and entry.images and entry.images[0].path
        view["compare"] = {
            "thumbnail": thumbnail,
            "not_stored": stored and had_photo,
            "appeal_quote": _quote(card.appeal_text),
            "appeal_payee": payee,
            "entry_photo": f"/registry-images/{entry.id}/0" if photo else None,
            "entry_quote": _quote(entry.story_text),
            "entry_payee": f"{official.hostname}{official.path}",
            "entry_name": entry.name,
            "verified_by": entry.verified_by,
        }
    return view
