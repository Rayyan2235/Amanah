"""The page shell every page extends (E54): base.html and the static files it loads."""

from pathlib import Path

HERE = Path(__file__).parent
STATIC_DIR = HERE / "static"
TEMPLATES_DIR = HERE / "templates"
