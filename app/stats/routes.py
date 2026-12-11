"""The /stats page (plan section 7): counts only, read from the one cache for the process."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.shared.web import TEMPLATES_DIR, shell_context
from app.stats.counts import StatsCache

HERE = Path(__file__).parent
templates = Jinja2Templates(
    directory=[HERE / "templates", TEMPLATES_DIR], context_processors=[shell_context]
)
router = APIRouter()
# One cache for the process: every visitor reads it, so the query runs at most once a minute.
stats_cache = StatsCache()


def _day(moment: datetime) -> str:
    utc = moment.astimezone(UTC)
    return f"{utc.day} {utc:%B %Y}"


def _clock(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%H:%M}"


def _number(value: int) -> str:
    return f"{value:,}"


templates.env.filters["day"] = _day
templates.env.filters["clock"] = _clock
templates.env.filters["number"] = _number


@router.get("/stats", response_class=HTMLResponse)
async def stats(request: Request) -> HTMLResponse:
    snapshot = await stats_cache.get()
    response = templates.TemplateResponse(
        request, "stats.html", {"snapshot": snapshot, "nav": "stats"}
    )
    response.headers["Cache-Control"] = "public, max-age=60"
    return response
