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


def test_the_icon_is_four_tiles_on_paper_and_one_is_red() -> None:
    """T5.13: the product's idea, a wall where one tile differs."""
    svg = ICON.read_text(encoding="utf-8")

    assert 'viewBox="0 0 32 32"' in svg
    assert re.findall(r'fill="(#[0-9a-f]{6})"', svg) == [
        token(name) for name in ("paper", "green", "mark", "green", "green")
    ]


def test_the_share_picture_is_1200_by_630_and_under_300_kb() -> None:
    with Image.open(SHARE) as picture:
        assert picture.format == "PNG"
        assert picture.size == (1200, 630)
    assert SHARE.stat().st_size < 300_000


def test_the_share_picture_is_the_headline_on_paper_beside_the_wall_with_its_red_tile() -> None:
    """T5.13: ink on the page's paper at the left, and one red tile in the wall at the right."""
    with Image.open(SHARE) as picture:
        rgb = picture.convert("RGB")

    assert rgb.getpixel((20, 600)) == pytest.approx(ImageColor.getrgb(token("paper")), abs=3)
    darkest = [low for low, _ in ImageStat.Stat(rgb.crop((60, 140, 460, 400))).extrema]
    assert darkest == pytest.approx(ImageColor.getrgb(token("ink")), abs=8)

    data = rgb.tobytes()
    red = [
        divmod(i, rgb.width)[::-1]
        for i, (r, g, b) in enumerate(zip(data[0::3], data[1::3], data[2::3], strict=True))
        if r > 170 and r > 2.5 * g and r > 2.5 * b
    ]
    # The app's own mark, at the top left, has a red tile too.
    wall = [x for x, y in red if y > 120]
    assert wall and min(wall) > rgb.width / 2
    assert max(wall) - min(wall) < 80, "one tile, not several"
