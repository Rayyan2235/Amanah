"""Plan 11: the tab icon and the share picture are the app's own files, small and text free."""

import re

from PIL import Image

from app.shared.web import STATIC_DIR

ICON = STATIC_DIR / "icon.svg"
SHARE = STATIC_DIR / "share.png"


def light_token(name: str) -> str:
    light = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8").split("}")[0]
    found = re.search(rf"--{name}: (#[0-9a-f]{{6}});", light)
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


def test_the_icon_is_the_star_in_accent_on_paper() -> None:
    svg = ICON.read_text(encoding="utf-8")

    assert 'viewBox="0 0 32 32"' in svg
    assert sorted(re.findall(r'fill="(#[0-9a-f]{6})"', svg)) == sorted(
        [light_token("paper"), light_token("accent")]
    )
    assert "<polygon" in svg


def test_the_share_picture_is_1200_by_630_and_under_300_kb() -> None:
    with Image.open(SHARE) as picture:
        assert picture.format == "PNG"
        assert picture.size == (1200, 630)
    assert SHARE.stat().st_size < 300_000
