"""The page shell every page extends (E54): base.html and the static files it loads."""

import re
from pathlib import Path

from starlette.requests import Request

from app.shared.config import get_settings

HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"
TEMPLATES_DIR = HERE / "templates"


def _paper() -> str:
    """The tab colour (plan 11): the light theme's paper, read from tokens.css, its one source."""
    found = re.search(r"--paper: (#[0-9a-f]{6});", (STATIC_DIR / "tokens.css").read_text("utf-8"))
    if found is None:
        raise RuntimeError("tokens.css defines no --paper colour")
    return found[1]


PAPER = _paper()


def public_base(request: Request) -> str:
    """The address shared links start with: the public one once deployed, else this request's."""
    return (get_settings().public_base_url or str(request.base_url)).rstrip("/")


def shell_context(request: Request) -> dict[str, str]:
    """What base.html needs on every page: the share picture's address and the tab colour."""
    return {"site_base": public_base(request), "paper": PAPER}
