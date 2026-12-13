"""Plan 12.7: the home page's story, as it reads with no script, and who sees it."""

import json
import re
import shutil
from collections.abc import Iterator
from dataclasses import replace
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.intake.compare import payee_rows
from app.intake.ratelimit import WebLimiter, web_limiter
from app.intake.web import EXAMPLES_DIR
from app.main import app
from app.pipeline import Appeal, Channel, build_deps, check_appeal
from app.registry.loader import DATA_DIR, load_registry
from app.shared.config import Settings
from app.shared.web import STATIC_DIR
from eval.run_eval import RecordedHttp, recorded_extractor

APPEAL, ORIGINAL = "example.net/pay/water-well", "example.org/demo/water-well"
WORDS_IN_ORDER = (
    "Before you give, check the appeal.",
    "It comes from someone you trust.",
    "A photo, a short story, a place to pay.",
    "Then it travels.",
    "Group to group, the photo stays the same.",
    "One line can change on the way.",
    "Same photo, same words, a different place to pay.",
    "We lay it beside the original.",
    "Now check yours.",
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


def story_of(html: str) -> str:
    found = re.search(r'<section class="story".*?</section>', html, re.DOTALL)
    assert found
    return found[0]


def chapters(html: str) -> list[str]:
    return story_of(html).split('<div class="chapter')[1:]


def words(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())


def slips(html: str) -> list[str]:
    """Each pay line, without the places where it may break."""
    return re.findall(r'<p class="fine payee">(.*?)</p>', html.replace("<wbr>", ""), re.DOTALL)


def marked(text: str, pieces: list[tuple[str, bool]]) -> bool:
    return text == "".join(f"<mark>{t}</mark>" if differs else t for t, differs in pieces)


def story_headline(html: str) -> str:
    found = re.search(r'<h2 class="verdict-words">(.*?)</h2>', chapters(html)[4], re.DOTALL)
    assert found
    return unescape(found[1])


def test_with_no_script_the_story_tells_every_chapter_in_order(home: str) -> None:
    page = words(home[home.index('<section class="story"') :])
    places = [page.index(line) for line in WORDS_IN_ORDER]

    assert places == sorted(places)
    assert len(chapters(home)) == 5
    html_tag = re.search(r"<html[^>]*>", home)
    assert html_tag and "data-story" not in html_tag[0]


def test_each_state_shows_one_h1(home: str) -> None:
    """The story's line is the h1. The folded form block has its own, which CSS shows in place
    of "Now check yours."."""
    assert len(re.findall(r"<h1", story_of(home))) == 1
    rest = home.replace(story_of(home), "")
    assert re.findall(r'<h([12]) class="headline (\w+)">', rest) == [("2", "told"), ("1", "folded")]
    assert len(re.findall(r"<h1", rest)) == 1

    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")
    assert re.search(
        r':root\[data-story="folded"\] :is\(\.story, \.told\),\s*'
        r':root:not\(\[data-story="folded"\]\) \.folded \{ display: none; \}',
        css,
    )


def test_a_second_visit_keeps_a_short_scene_until_a_result_takes_its_place() -> None:
    """T5.9: from 960 the form comes first, under the same painting. Its line is then the h1."""
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")
    start = css.index("@supports selector(:has(a)) {")
    rule = css[start:]

    assert "@media (min-width: 960px) {" in rule
    assert ':root[data-story="folded"]:not(:has(#flow .card)) {' in rule
    for shown in (".story { display: block; }", ".story ~ #flow .told { display: block;"):
        assert shown in rule
    for hidden in (".track, .first .button", ".story ~ #flow .folded"):
        assert f"{hidden} {{ display: none; }}" in rule
    assert css.index(".story, .told)") < start, "it only wins when it comes later"


def test_the_slips_mark_what_payee_rows_marks(home: str) -> None:
    appeal, original = payee_rows(APPEAL, ORIGINAL)
    trusted, travels, changed, beside, alone = (slips(chapter) for chapter in chapters(home))

    assert trusted == [ORIGINAL] and travels == [ORIGINAL] * 6 and alone == [ORIGINAL]
    assert len(changed) == 1 and marked(changed[0], appeal)
    assert len(beside) == 2 and marked(beside[0], appeal) and marked(beside[1], original)


def test_chapter_4_names_both_addresses_and_marks_them_like_the_slips(home: str) -> None:
    """T5.9: on a phone its slips are too small to read, so the words carry the two addresses."""
    appeal, original = payee_rows(APPEAL, ORIGINAL)
    found = re.search(r'<p class="small addresses">(.*?)</p>', chapters(home)[3], re.DOTALL)
    assert found
    row = r'<span class="muted">([^<]*)</span> <span class="([^"]*)">(.*?)</span>'
    rows = re.findall(row, found[1])

    assert [(name, style) for name, style, _ in rows] == [
        ("This appeal", "payee"),
        ("The original", "payee original"),
    ]
    shown = [address.replace("<wbr>", "") for _, _, address in rows]
    assert marked(shown[0], appeal) and marked(shown[1], original)


def test_the_addresses_come_from_the_copy_example_and_the_registry() -> None:
    example = json.loads((EXAMPLES_DIR / "copy.json").read_text(encoding="utf-8"))
    entry = load_registry().get("demo-water-well")

    assert entry is not None and example["image_of"] == entry.id
    assert f"https://{APPEAL}" in example["text"] and entry.story_text in example["text"]
    assert str(entry.official_url) == f"https://{ORIGINAL}"
    template = Path("app/intake/templates/story.html").read_text(encoding="utf-8")
    assert "example.net" not in template and "example.org" not in template


@pytest.mark.anyio
async def test_the_story_ends_on_the_headline_the_copy_example_gets(
    home: str, tmp_path: Path
) -> None:
    """The real checks run on the example, with no network and the photo's text read."""
    example = json.loads((EXAMPLES_DIR / "copy.json").read_text(encoding="utf-8"))
    registry = load_registry()
    entry = registry.get(example["image_of"])
    assert entry is not None and entry.images[0].path is not None
    photo = shutil.copy(DATA_DIR / entry.images[0].path, tmp_path / "appeal.jpg")
    deps = replace(
        build_deps(Settings(), registry, RecordedHttp()), extract_llm=recorded_extractor("")
    )

    result = await check_appeal(
        Appeal(text=example["text"], image_paths=(str(photo),), channel=Channel.EVAL), deps
    )

    assert story_headline(home) == result.wording.headline


def test_pictures_are_hidden_from_screen_readers_and_the_change_is_said_once(home: str) -> None:
    story = story_of(home)

    assert len(re.findall(r'<div class="picture[^"]*" aria-hidden="true">', story)) == 5
    assert re.search(r'<img class="scene" src="/static/well-wide\.webp"[^>]* alt=""', story)
    assert f"The address it pays to changed from {ORIGINAL} to {APPEAL}." in story


def test_every_chapter_with_a_slip_says_it_is_made_up(home: str) -> None:
    for chapter in chapters(home):
        assert slips(chapter) and "Made up example" in words(chapter)


def test_the_comparison_is_a_list_of_three_rows(home: str) -> None:
    rows = re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", chapters(home)[3], re.DOTALL)

    assert [(name, words(value)) for name, value in rows] == [
        ("Photo", "Same"),
        ("Story", "Same"),
        ("Pays to", "Different"),
    ]


def test_a_page_that_comes_back_from_a_check_opens_folded(client: TestClient) -> None:
    refused = client.post("/check", data={"text": ""})

    assert refused.status_code == 422
    assert '<html lang="en" data-story="folded">' in refused.text


def test_only_the_home_page_tells_the_story(client: TestClient) -> None:
    for path in ("/stats", "/result/zZ9yY8xX7wW6vV5u"):
        html = client.get(path).text
        assert 'class="story"' not in html and "story.css" not in html, path
        assert "data-story" not in html, path


def test_the_bar_on_the_home_page_leads_to_the_form(client: TestClient, home: str) -> None:
    link = '<a class="to-check" href="/#check">Check an appeal</a>'

    assert link in home[home.index("<header") : home.index("</header>")]
    assert link not in client.get("/stats").text


def test_the_footer_holds_the_ways_the_phone_bar_has_no_room_for(client: TestClient) -> None:
    for path in ("/", "/stats"):
        html = client.get(path).text
        footer = html[html.index("<footer") :]
        assert 'href="/#how">How it works</a>' in footer and 'href="/stats"' in footer, path


MOTION = STATIC_DIR / "motion.js"


def test_the_motion_script_runs_before_the_styles_and_the_first_paint(home: str) -> None:
    tag = '<script src="/static/motion.js"></script>'

    assert tag in home
    assert home.index(tag) < home.index('rel="stylesheet"')


def test_storage_that_refuses_never_breaks_the_page() -> None:
    """A private window can throw on localStorage, so it is read and written in one place each."""
    script = MOTION.read_text(encoding="utf-8")

    assert len(re.findall(r"localStorage\.", script)) == 2
    assert re.search(r"try \{\s*return localStorage\.getItem\(key\);\s*\} catch", script)
    assert re.search(r"try \{\s*localStorage\.setItem\(key, value\);\s*\} catch", script)


def test_the_visitors_choice_of_motion_rules_every_moving_part() -> None:
    """The attribute decides; with no script the system setting still does."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    start = css.index("@media (prefers-reduced-motion: reduce)")
    system = css[start : css.index("\n}\n", start)]
    always = css.replace(system, "")

    for part in (
        " .checking.htmx-request::before { width: 100%; animation: none; }",
        "::view-transition-group(*), ",
        "::view-transition-old(*), ",
        "::view-transition-new(*) { animation: none; }",
        " .button { transition: none; }",
    ):
        assert f':root[data-motion="off"]{part}' in always, part
        assert f':root:not([data-motion="on"]){part}' in system, part


def test_a_swapped_in_check_folds_the_story_and_shows_its_top() -> None:
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    swap = script[script.index('"htmx:afterSwap"') :]
    swap = swap[: swap.index("\n});\n")]

    assert 'document.documentElement.dataset.story = "folded"' in swap
    assert "scrollTo(0, 0)" in swap


def test_one_switch_names_both_ways_and_needs_the_script(home: str) -> None:
    """T5.11: one real button for the still and the moving story, beside the first message, where
    the motion starts. It is shown only once motion.js has run."""
    story = story_of(home)
    switches = re.findall(r"<button[^>]*data-motion-switch[^>]*>.*?</button>", story)
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")

    assert len(switches) == 1 and switches[0] in chapters(home)[0]
    assert 'type="button"' in switches[0]
    assert words(switches[0].replace("</span>", "</span> ")) == "Play the story Stop the motion"
    assert ".switch { display: none;" in css
    assert ":root[data-motion] .switch { display: inline-flex; }" in css


def test_the_focus_ring_is_ink_on_every_picture_of_the_story() -> None:
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")

    assert ".story :focus-visible { outline-color: var(--ink); }" in css


def test_each_chapter_stands_on_its_own_hour_and_the_stage_holds_all_five(home: str) -> None:
    """T5.11: a picture that tells nothing new to a screen reader, and loads when it is near, so
    the opening does not wait for it."""
    hour = r'<img class="hour" src="/static/hour-(\d)\.webp"[^>]* alt="" loading="lazy">'
    day = re.search(r'<div class="day" aria-hidden="true">(.*?)</div>', home, re.DOTALL)

    assert day and re.findall(hour, day[1]) == ["1", "2", "3", "4", "5"]
    assert [re.findall(hour, chapter) for chapter in chapters(home)] == [[n] for n in "12345"]
    assert home.count("/static/hour-") == 10
    opening = home[home.index('class="scene"') :]
    assert "lazy" not in opening[: opening.index(">")]


def test_play_starts_the_story_at_its_beginning() -> None:
    script = (STATIC_DIR / "story.js").read_text(encoding="utf-8")
    click = script[script.index('addEventListener("click"') :]
    click = click[: click.index("\n  });")]

    assert 'if (layout) scrollTo({ top: start(), behavior: "instant" });' in click


def test_the_stage_is_cut_from_the_same_slips(home: str) -> None:
    """The script copies these, so the moving story cannot show another address."""
    found = re.findall(r'<template id="story-(\w+)">(.*?)</template>', home, re.DOTALL)
    appeal, original = payee_rows(APPEAL, ORIGINAL)

    assert [name for name, _ in found] == ["copy", "appeal", "original"]
    pay = [slips(html)[0] for _, html in found]
    assert pay[0] == ORIGINAL
    assert marked(pay[1], appeal)
    assert marked(pay[2], original)
    # story.js swaps these one for one, so each changed part needs the part it replaces.
    assert pay[1].count("<mark>") == pay[2].count("<mark>") > 0


def test_the_moving_address_changes_in_one_step() -> None:
    """T5.11: letter by letter it read "net/pemo" for a moment, which is nobody's address."""
    script = (STATIC_DIR / "story.js").read_text(encoding="utf-8")

    assert "const text = changed ? after : before;" in script
    assert script.count("mark.textContent = ") == 1 and "mark.textContent = text;" in script


def test_the_moving_story_starts_only_from_the_script() -> None:
    """With story.js blocked, every stage rule stays off and the still story shows."""
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")
    stage = css[css.index("/* The moving stage") :]
    rules = re.findall(r"^\s*([^@{}/*\s][^{}]*?) \{", stage, re.MULTILINE)

    hiding = [rule for rule in rules if ".chapter" in rule or ".picture" in rule]
    assert hiding
    assert all("[data-stage]" in rule for rule in hiding)


def test_only_the_form_is_called_check(client: TestClient, home: str) -> None:
    """The bar's link leads to id="check". A result that took the name kept the link on itself."""
    result = client.post("/check", data={"example": "copy"})
    swapped = client.post("/check", data={"example": "copy"}, headers={"HX-Request": "true"})

    assert home.count('id="check"') == 1 and '<form id="check"' in home
    for html in (result.text, swapped.text):
        assert 'id="card-headline"' in html
        assert 'id="check"' not in html
    assert 'href="/#check"' in result.text


def test_check_an_appeal_loads_the_home_page_when_a_card_took_the_form() -> None:
    """Without this the link changes only the address, since no form is there to scroll to."""
    script = MOTION.read_text(encoding="utf-8")
    start = script.index("""closest('a[href$="#check"]')""")
    link = script[start : script.index("[data-unfold]", start)]

    assert 'if (!document.querySelector("#check")' in link
    assert 'location.assign("/")' in link


def test_the_form_lands_below_the_bar_and_the_story_wraps_well() -> None:
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")

    assert "#check { scroll-margin-top: var(--space-4); }" in css
    assert "  text-wrap: pretty;\n" in (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    # One edge for the opening and the chapters.
    edge = "max(var(--gutter), calc((100% - var(--content)) / 2))"
    assert f"padding-inline: {edge};" in css
    assert f".first, .chapter {{ padding-inline: {edge}; }}" in css


def test_the_picture_is_credited_in_the_opening_and_the_footer(home: str) -> None:
    credit = "Picture drawn for Amanah"
    footer = home[home.index("<footer") :]

    assert f'<p class="credit">{credit}</p>' in story_of(home)
    assert f"<p>{credit}</p>" in footer
    assert "stand in" not in home.lower()


def test_every_chapter_s_picture_is_a_numbered_figure(home: str) -> None:
    """Plan 13.6: what Amanah says is in the last caption, so no small label stands above it."""
    captions = re.findall(r'<p class="figure">([^<]*)</p>', story_of(home))

    made_up = [f"Fig. {number}. Made up example." for number in range(1, 5)]
    assert captions == [*made_up, "Fig. 5. What Amanah says. Made up example."]


# Each window, and where the scene looks there, as story.css has it.
@pytest.mark.parametrize(
    ("width", "height", "look"),
    [
        (320, 640, 0.74),
        (360, 640, 0.74),
        (375, 812, 0.74),
        (414, 896, 0.74),
        (768, 1024, 0.7),
        (960, 700, 0.7),
        (1280, 695, 0.7),
        (1920, 1000, 0.7),
    ],
)
def test_ink_reads_on_the_scene_under_the_words(width: int, height: int, look: float) -> None:
    """Plan 13.4: the words stand straight on the art, so 4.5 to 1 must hold at the darkest spot.
    A leaf behind a letter fails here. The headline is 5.55 times its size wide. T5.10: the scene
    fills the window and runs up under the bar, so the name stands on it too."""
    edge = max(16 if width < 640 else 40, (width - 1120) / 2)
    size = min(max(88, 0.084 * width), 120) if width >= 960 else min(max(44, 0.14 * width), 72)
    start = 56 + (40 if width < 640 else 64)
    places = {
        "name": (edge, 12, edge + 80, 44),
        "headline": (edge, start, edge + 5.55 * size, start + 2.08 * size),
        "credit": (edge, height - 42, edge + 190, height - 18),
    }

    ink = _light(bytes((0x17, 0x17, 0x17)))
    for name, place in places.items():
        darkest = min(_spots("well-wide.webp", (width, height), look, place))
        assert (darkest + 0.05) / (ink + 0.05) >= 4.5, name


# Each window, and how far right and down the words of chapters 1 to 5 reach in Chrome.
@pytest.mark.parametrize(
    ("width", "height", "ends"),
    [
        (320, 640, [(258, 338), (276, 192), (242, 288), (304, 416), (269, 317)]),
        (360, 640, [(317, 262), (276, 192), (314, 240), (344, 376), (336, 263)]),
        (375, 812, [(317, 262), (276, 192), (314, 240), (359, 376), (336, 263)]),
        (768, 1024, [(549, 214), (385, 164), (528, 164), (713, 272), (504, 187)]),
        (960, 600, [(366, 294), (385, 190), (447, 272), (390, 352), (412, 352)]),
        (1366, 625, [(578, 342), (474, 215), (581, 292), (556, 400), (650, 360)]),
        (1440, 900, [(641, 378), (530, 247), (643, 328), (593, 436), (634, 402)]),
        (1920, 1000, [(901, 394), (786, 260), (903, 344), (833, 452), (876, 413)]),
    ],
)
def test_ink_reads_on_every_hour_under_its_words(
    width: int, height: int, ends: list[tuple[int, int]]
) -> None:
    """T5.11: the words stand on the sky. In a window of 960 by 600 the caption of chapter 4 stood
    on a dark dune, at 3.7 to 1, so the picture is never lower than 640 px."""
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")
    assert "height: max(100%, 640px); object-fit: cover; object-position: 70% 0; }" in css
    assert ".day .hour:nth-child(-n + 2) { object-position: 12% 0; }" in css

    edge = max(16 if width < 640 else 40, (width - 1120) / 2)
    window = (width, max(height - 56, 640))
    ink = _light(bytes((0x17, 0x17, 0x17)))
    for hour, (right, end) in enumerate(ends, start=1):
        look = 0.12 if width < 640 and hour <= 2 else 0.7
        place = (edge, 24, right, end)
        darkest = min(_spots(f"hour-{hour}.webp", window, look, place, down=0))
        assert (darkest + 0.05) / (ink + 0.05) >= 4.5, hour


@pytest.mark.parametrize(
    ("width", "height"), [(960, 600), (1280, 720), (1440, 900), (1920, 1000), (2560, 1300)]
)
def test_ink_reads_on_the_short_scene_of_a_second_visit(width: int, height: int) -> None:
    band = round(max(316, 0.4 * height + 56))
    edge, size = max(40, (width - 1120) / 2), min(max(56, 0.05 * width), 64)
    places = {
        "name": (edge, 12, edge + 80, 44),
        "headline": (edge, 96, edge + 5.55 * size, 96 + 2.08 * size),
        "credit": (edge, band - 42, edge + 190, band - 18),
    }

    ink = _light(bytes((0x17, 0x17, 0x17)))
    for name, place in places.items():
        darkest = min(_spots("well-wide.webp", (width, band), 0.7, place, down=0.82))
        assert (darkest + 0.05) / (ink + 0.05) >= 4.5, name


def test_the_bar_is_paper_before_the_first_words_reach_it() -> None:
    """T5.10: the opening starts 40 px under the bar on a phone, so the bar turns in those 40. The
    links have leaves behind them and stand on paper all the time."""
    css = (STATIC_DIR / "story.css").read_text(encoding="utf-8")

    turns = "animation-timeline: scroll(root); animation-range: 0 var(--space-5); }"
    assert css.count(turns) == css.count("animation: to-paper linear both;") == 2
    assert "padding-block: calc(var(--topbar) + var(--space-5)) var(--space-2); }" in css
    links = re.search(r"\n\.topnav \{([^}]*)\}", css)
    assert links and "background: var(--paper);" in links[1]


@pytest.mark.parametrize(
    ("width", "height"),
    [(320, 640), (375, 812), (768, 1024), (960, 600), (1280, 600), (1536, 695), (1920, 1000)],
)
def test_the_last_sentence_reads_on_the_evening_sky(width: int, height: int) -> None:
    """T5.9: white words, so 4.5 to 1 must hold at the lightest spot under them. The band follows
    the window's width too, or a low window shows the bright horizon behind the words."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "height: max(70svh, 40vw); min-height: var(--ending);" in css

    band = round(max(440, 0.7 * height, 0.4 * width))
    edge = max(16 if width < 640 else 40, (width - 1120) / 2)
    size = min(max(44, 0.046 * width), 64) if width >= 960 else 40
    start = 112 if width >= 960 else 56
    # One line is 7.75 times its size wide. At 320 the sentence takes two.
    lines = 1 if width - 2 * edge >= 7.75 * size else 2
    place = (edge, start, min(edge + 7.75 * size, width - edge), start + lines * 1.3 * size)

    lightest = max(_spots("well-evening.webp", (width, band), 0.71, place))
    assert 1.05 / (lightest + 0.05) >= 4.5


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (320, 568),
        (375, 812),
        (768, 1024),
        (960, 600),
        (1280, 600),
        (1366, 625),
        (1536, 695),
        (1920, 940),
        (2560, 1200),
    ],
)
def test_white_reads_on_the_evening_of_a_page_with_nothing_to_show(width: int, height: int) -> None:
    """T5.10: a missing result and the stats with no counts. At a laptop's 1366 by 625 the words
    stood on the bright horizon, so the picture is at least 45 hundredths as high as wide."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert "height: max(100svh - var(--topbar), 45vw); min-height: var(--lost);" in css
    assert "  .ending:not(.lost) { padding-block: var(--space-7); }" in css

    page = round(max(600, height - 56, 0.45 * width))
    edge = max(16 if width < 640 else 40, (width - 1120) / 2)
    size = 80 if width >= 960 else min(max(52, 0.16 * width), 72)
    lines = 3 if width < 400 else 2
    under = 64 + lines * 1.04 * size
    # The sentence is 18 px on lines of 28, and takes two lines on a phone.
    last = under + 8 + (56 if width < 640 else 28)
    places = {
        "headline": (edge, 64, min(edge + 8 * size, width - edge), under),
        "sentence": (edge, under + 8, min(edge + 420, width - edge), last),
    }
    for name, place in places.items():
        lightest = max(_spots("well-evening.webp", (width, page), 0.71, place))
        assert 1.05 / (lightest + 0.05) >= 4.5, name


def test_the_words_read_before_the_paintings_have_loaded() -> None:
    """T5.11: on a slow connection the white words stood on white paper until the evening came."""
    styles = [(STATIC_DIR / f"{name}.css").read_text(encoding="utf-8") for name in ("app", "story")]
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    sky = dict(re.findall(r"--sky-(\w+): #([0-9a-f]{6});", tokens))
    light = {name: _light(bytes.fromhex(colour)) for name, colour in sky.items()}

    evening = re.search(r"\n\.ending img \{([^}]*)\}", styles[0])
    assert evening and "background: var(--sky-evening);" in evening[1]
    assert 1.05 / (light.pop("evening") + 0.05) >= 4.5

    assert "\n.scene { background: var(--sky-dawn); }" in styles[1]
    for hour in range(1, 6):
        assert f'.hour[src*="hour-{hour}"] {{ background: var(--sky-{hour}); }}' in styles[1]
    ink = _light(bytes((0x17, 0x17, 0x17)))
    assert sorted(light) == ["1", "2", "3", "4", "5", "dawn"]
    assert all((colour + 0.05) / (ink + 0.05) >= 4.5 for colour in light.values())


def _spots(
    picture: str,
    window: tuple[int, int],
    look: float,
    place: tuple[float, float, float, float],
    down: float = 1,
) -> list[float]:
    """How light the picture is at each spot of one place, when it covers the window."""
    (width, height), (x1, y1, x2, y2) = window, place
    with Image.open(STATIC_DIR / picture) as scene:
        scale = max(width / scene.width, height / scene.height)
        left, top = (scene.width * scale - width) * look, (scene.height * scale - height) * down
        part = scene.convert("RGB").crop(
            (
                round((left + x1) / scale),
                round((top + y1) / scale),
                round((left + x2) / scale),
                round((top + y2) / scale),
            )
        )
    # Four pixels on the screen make one spot, about the width of a letter's stroke.
    data = part.resize((round((x2 - x1) / 4), round((y2 - y1) / 4)), Image.Resampling.BOX).tobytes()
    return [_light(data[i : i + 3]) for i in range(0, len(data), 3)]


def _light(pixel: bytes) -> float:
    parts = [v / 255 for v in pixel]
    red, green, blue = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue
