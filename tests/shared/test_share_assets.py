"""Plan 11: the tab icon and the share picture are the app's own files, and small."""

import re

import pytest
from PIL import Image, ImageColor, ImageStat

from app.shared.web import STATIC_DIR

ICON = STATIC_DIR / "icon.svg"
SHARE = STATIC_DIR / "share.png"


def token(name: str) -> str:
    css = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    found = re.search(rf"--{name}: (#[0-9a-f]{{6}});", css)
    assert found
    return found[1]


def test_the_icon_has_no_text_and_loads_nothing() -> None:
    svg = ICON.read_text(encoding="utf-8")

    assert "<text" not in svg
    assert "href" not in svg and "url(" not in svg
    # The one address is the SVG namespace, which names the format and is never fetched.
    namespace = r'<svg xmlns="http://[^"]+/2000/svg"'
    assert re.match(namespace, svg)
    assert "//" not in re.sub(namespace, "", svg)


def test_the_icon_is_a_white_slip_on_ink_with_one_line_in_the_mark() -> None:
    """Plan 12.4: the product's idea, a message where one line differs."""
    svg = ICON.read_text(encoding="utf-8")

    assert 'viewBox="0 0 32 32"' in svg
    assert re.findall(r'fill="(#[0-9a-f]{6})"', svg) == [
        token(name) for name in ("ink", "paper-raised", "ink", "ink", "mark")
    ]


def test_the_share_picture_is_1200_by_630_and_under_300_kb() -> None:
    with Image.open(SHARE) as picture:
        assert picture.format == "PNG"
        assert picture.size == (1200, 630)
    assert SHARE.stat().st_size < 300_000


def test_the_share_picture_is_the_painted_scene_with_words_on_its_sky_and_sand() -> None:
    """T5.9: the headline stands on the sky, top left, and the name on the sand, bottom left."""
    with Image.open(SHARE) as picture:
        rgb = picture.convert("RGB")

    for ground, corner, words in (
        ("#f2c1a2", (0, 0, 60, 60), (60, 72, 740, 280)),
        ("#ba915d", (0, 570, 60, 630), (60, 540, 220, 590)),
    ):
        darkest = [low for low, _ in ImageStat.Stat(rgb.crop(words)).extrema]
        assert ImageStat.Stat(rgb.crop(corner)).mean == pytest.approx(
            ImageColor.getrgb(ground), abs=8
        )
        assert darkest == pytest.approx(ImageColor.getrgb(token("ink")), abs=8)
