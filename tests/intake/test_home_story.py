"""The home page's story (T5.13): four steps beside one wall of tiles, and who sees them."""

import json
import re
from collections.abc import Iterator
from html import unescape

import pytest
from fastapi.testclient import TestClient

from app.intake.compare import payee_rows
from app.intake.ratelimit import WebLimiter, web_limiter
from app.intake.web import EXAMPLES_DIR
from app.main import app
from app.registry.loader import load_registry
from app.shared.web import STATIC_DIR

APPEAL, ORIGINAL = "example.net/pay/water-well", "example.org/demo/water-well"
STEPS = (
    ("It comes from someone you trust.", "A photo, a short story, a place to pay."),
    ("One line can change on the way.", "Same photo, same words, a different place to pay."),
    ("We lay it beside the original.",),
    ("You give through the original.", "Every answer ends with a safe place to give."),
)


@pytest.fixture(scope="module")
def started() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(started: TestClient) -> Iterator[TestClient]:
    limiter = WebLimiter()
    app.dependency_overrides[web_limiter] = lambda: limiter
    yield started
    app.dependency_overrides.pop(web_limiter, None)


@pytest.fixture
def home(client: TestClient) -> str:
    return client.get("/").text


def words(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())


def walk(html: str) -> tuple[str, str, str]:
    """The form or the card, the wall beside it, and the steps of the story."""
    places = [html.index(mark) for mark in ('class="walk', 'id="flow"', 'class="side', 'id="how"')]
    steps = re.search(r'<(\w+)[^>]* class="steps"|<(\w+) class="steps"', html)
    assert steps and places == sorted(places)
    assert places[2] < steps.start() < places[3]
    return (
        html[places[1] : places[2]],
        html[places[2] : steps.start()],
        html[steps.start() : places[3]],
    )


def steps(html: str) -> list[str]:
    return re.findall(r'<section class="step"[^>]*>(.*?)</section>', walk(html)[2], re.DOTALL)


def marked(html: str, pieces: list[tuple[str, bool]]) -> bool:
    """These are the pieces of one address, in order, with only its differing parts marked."""
    shown = html.replace("<wbr>", "")
    found = re.findall(r"<(mark|u)>(.*?)</\1>", shown)
    return [text for _, text in found] == [text for text, differs in pieces if differs] and (
        words(shown) == "".join(text for text, _ in pieces)
    )


def addresses(html: str) -> list[str]:
    return re.findall(r'<p class="[^"]*\b(?:address|payee)\b[^"]*">(.*?)</p>', html, re.DOTALL)


def test_the_story_is_told_in_four_steps_with_no_script(home: str) -> None:
    """The words are in the page itself, and no rule hides them while the script is away."""
    told = steps(home)

    assert len(told) == 4
    for step, said in zip(told, STEPS, strict=True):
        places = [words(step).index(sentence) for sentence in said]
        assert places == sorted(places)
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    for selector, rule in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(r"\.steps?\b", selector) and re.search(r"display: none|opacity: 0", rule):
            assert ":has(.card)" in selector, selector


def test_the_form_comes_first_then_the_wall_then_the_steps(home: str) -> None:
    """The order a screen reader and the Tab key follow. The wall adds nothing to read."""
    flow, side, _ = walk(home)

    assert '<form id="check"' in flow and "<h1" in flow
    assert 'aria-hidden="true"' in side[: side.index(">")]
    assert not re.search(r"<(a|button|input|textarea)\b", side)
    assert all('alt=""' in image for image in re.findall(r"<img[^>]*>", side))


def test_the_wall_beside_the_story_has_one_red_tile_and_the_second_wall_has_none(
    home: str,
) -> None:
    """One red tile is the one thing that differs. The original beside it is whole."""
    side = walk(home)[1]

    assert side.count('src="/static/wall-red.webp"') == 1
    assert side.count('src="/static/wall.webp"') == 2
    assert "hole" not in side


def test_the_third_step_names_both_addresses_with_the_difference_marked(home: str) -> None:
    step = steps(home)[2]
    appeal, original = payee_rows(APPEAL, ORIGINAL)
    shown = addresses(step)

    assert len(shown) == 2 and marked(shown[0], appeal) and marked(shown[1], original)
    assert words(step).index("This appeal pays to") < words(step).index("The original pays to")


def test_the_wall_shows_the_message_then_only_the_line_that_changed(home: str) -> None:
    side = walk(home)[1]

    assert 'src="/registry-images/demo-water-well/0"' in side
    assert [words(address) for address in addresses(side)] == [ORIGINAL, APPEAL]
    message, changed = side.split('<div class="slip changed"')
    assert "<mark>" not in message and "<mark>" in changed


def test_the_addresses_come_from_the_copy_example_and_the_registry() -> None:
    example = json.loads((EXAMPLES_DIR / "copy.json").read_text(encoding="utf-8"))
    entry = load_registry().get("demo-water-well")

    assert entry is not None and example["image_of"] == entry.id
    assert f"https://{APPEAL}" in example["text"] and entry.story_text in example["text"]
    assert str(entry.official_url) == f"https://{ORIGINAL}"


def test_the_story_s_example_is_named_as_made_up(home: str) -> None:
    _, side, told = walk(home)

    assert "ade up example" in words(side + told)


@pytest.mark.parametrize("path", ["/", "/result/1", "/stats"])
def test_each_page_has_one_h1(client: TestClient, path: str) -> None:
    assert len(re.findall(r"<h1\b", client.get(path).text)) == 1


def test_an_error_keeps_the_first_screen_with_its_wall_and_its_story(client: TestClient) -> None:
    html = client.post("/check", data={"text": " "}).text

    assert len(re.findall(r"<h1\b", html)) == 1
    assert 'id="appeal-error"' in walk(html)[0] and len(steps(html)) == 4


def test_a_result_takes_the_page_and_the_wall_and_the_story_step_aside(client: TestClient) -> None:
    """By CSS alone, so it also holds when htmx swaps the card into a page with a story."""
    html = client.post("/check", data={"example": "copy"}).text
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    hidden = [
        selector
        for selector, rule in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if "display: none" in rule and ".walk:has(.card)" in selector
    ]

    assert 'class="card' in walk(html)[0] and len(re.findall(r"<h1\b", html)) == 1
    assert hidden and ".side" in "".join(hidden) and ".steps" in "".join(hidden)


def test_nothing_is_stored_and_the_motion_needs_no_switch(home: str) -> None:
    """T5.13: the form is always first, and less motion shows the same steps at once."""
    ours = [path for path in STATIC_DIR.glob("*.js") if path.name != "htmx.min.js"]
    scripts = "".join(path.read_text(encoding="utf-8") for path in ours)

    assert "data-motion" not in home and "Play the story" not in home
    assert len(ours) == 2
    for gone in ("dataset.motion", "dataset.story", "localStorage", "sessionStorage"):
        assert gone not in scripts, gone


def test_only_the_home_page_tells_the_story(client: TestClient) -> None:
    for path in ("/result/1", "/stats"):
        html = client.get(path).text
        assert 'class="step"' not in html and "story.js" not in html, path


def test_the_footer_holds_the_ways_the_phone_bar_has_no_room_for(client: TestClient) -> None:
    for path in ("/", "/stats"):
        html = client.get(path).text
        footer = html[html.index("<footer") :]
        assert '<a href="/#how">How it works</a>' in footer and 'href="/stats"' in footer, path


def test_only_the_form_is_called_check(client: TestClient, home: str) -> None:
    """Links that offer a check lead to id="check"."""
    result = client.post("/check", data={"example": "unknown"}).text

    assert home.count('id="check"') == 1 and '<form id="check"' in home
    assert 'id="check"' not in result
