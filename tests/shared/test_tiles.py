"""T5.13: the wall of tiles is the app's only picture, and every file the pages name is here."""

import re
from pathlib import Path

import pytest
from PIL import Image

from app.shared.web import STATIC_DIR

ROOT = Path(__file__).parents[2]
NAMED = re.compile(r"/static/([\w./-]+\.\w+)")
ODD = re.compile(r"/static/(\w+-\{\{ odd \}\}\.webp)")
GONE = (
    "well-wide.webp",
    "well-evening.webp",
    "desert.webp",
    *(f"hour-{hour}.webp" for hour in range(1, 6)),
    "fonts/instrument-serif.woff2",
    "motion.js",
    "story-frame.js",
    "story.css",
)


def sources() -> str:
    """Every template, style and script of ours that can name a file."""
    paths = [
        *(ROOT / "app").rglob("templates/**/*.html"),
        *STATIC_DIR.glob("*.css"),
        *(path for path in STATIC_DIR.glob("*.js") if path.name != "htmx.min.js"),
    ]
    assert len(paths) > 10
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def test_every_file_a_page_names_is_here_and_every_file_here_is_named() -> None:
    text = sources()
    # wall.html writes the odd tile's name from the word the page gives it.
    odd = {
        name.replace("{{ odd }}", word) for name in ODD.findall(text) for word in ("red", "hole")
    }
    named = set(NAMED.findall(text)) | odd
    here = {
        path.relative_to(STATIC_DIR).as_posix()
        for path in STATIC_DIR.rglob("*")
        if path.is_file() and path.suffix != ".txt"
    }

    assert named == here
    assert here.isdisjoint(GONE)


def test_each_font_keeps_its_licence() -> None:
    fonts = {path.stem for path in (STATIC_DIR / "fonts").glob("*.woff2")}

    assert fonts == {"geist", "geist-mono"}
    assert {path.stem for path in (STATIC_DIR / "fonts").glob("*.txt")} == {
        f"OFL-{font}" for font in fonts
    }


@pytest.mark.parametrize(
    ("wall", "size", "odd"),
    [("wall", (1400, 1960), (130, 181)), ("wide", (2400, 1100), (137, 191))],
)
def test_the_red_tile_and_the_empty_place_are_the_same_tile_of_the_wall(
    wall: str, size: tuple[int, int], odd: tuple[int, int]
) -> None:
    """Each is laid over the same place, so both must have one size and clear corners."""
    with Image.open(STATIC_DIR / f"{wall}.webp") as picture:
        assert picture.size == size
    for name in ("red", "hole"):
        with Image.open(STATIC_DIR / f"{wall}-{name}.webp") as tile:
            assert tile.size == odd and tile.mode == "RGBA"
            corner = tile.getpixel((odd[0] - 1, odd[1] - 1))
        assert isinstance(corner, tuple) and corner[3] == 0, name


def test_only_the_red_tile_is_red() -> None:
    """Red says that something differs, so the wall and the empty place hold none."""

    def red(name: str) -> int:
        with Image.open(STATIC_DIR / name) as picture:
            data = picture.convert("RGBA").resize((200, 200)).tobytes()
        pixels = zip(data[0::4], data[1::4], data[2::4], data[3::4], strict=True)
        return sum(1 for r, g, b, a in pixels if a > 200 and r > 150 and r > 2 * g and r > 2 * b)

    assert red("wall-red.webp") > 5_000 and red("wide-red.webp") > 5_000
    for name in ("wall.webp", "wide.webp", "wall-hole.webp", "wide-hole.webp"):
        assert red(name) == 0, name


def test_the_pictures_are_small_enough_for_a_phone() -> None:
    assert all(path.stat().st_size < 210_000 for path in STATIC_DIR.glob("*.webp"))
