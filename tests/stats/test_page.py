"""Plan section 7.7 tests 3, 4, 5, 10 and 11: the /stats page, with a fake counts query."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import ImageFont

from app.main import app as main_app
from app.shared.config import get_settings
from app.shared.db import DatabaseError
from app.shared.web import STATIC_DIR
from app.stats import routes
from app.stats.counts import Counts, StatsCache

BANNED = re.compile(
    r"\b(scam|scammer|scams|fraud|fraudulent|fake|hoax|liar|stolen|steal|criminal)\b",
    re.IGNORECASE,
)
ASSET = re.compile(r"""(?:src=|<link[^>]*href=|url\()\s*["']?(https?:)?//""", re.IGNORECASE)
READ_AT = datetime(2026, 12, 10, 14, 5, tzinfo=UTC)
SINCE = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)
ROWS = [
    ("Checks run", "1,204"),
    ("Different payment details", "17"),
    ("Matched a verified fundraiser", "301"),
    ("Registered charity", "42"),
    ("No match found", "844"),
    ("Give safely taps on the web", "96"),
    ("Checked on the web", "1,000"),
    ("Checked on WhatsApp", "204"),
]


def counts(checks: int, different_payee: int = 0) -> Counts:
    return Counts(
        checks=checks,
        different_payee=different_payee,
        verified=301,
        charity=42,
        no_match=844,
        give_taps=96,
        web=1000,
        whatsapp=204,
        since=SINCE if checks else None,
    )


@dataclass
class Query:
    answer: Counts | Exception
    calls: int = 0

    async def __call__(self) -> Counts:
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def serve(monkeypatch: pytest.MonkeyPatch, answer: Counts | Exception) -> tuple[TestClient, Query]:
    query = Query(answer)
    monkeypatch.setattr(routes, "stats_cache", StatsCache(query, clock=lambda: READ_AT))
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), query


def page(monkeypatch: pytest.MonkeyPatch, answer: Counts | Exception) -> str:
    client, _ = serve(monkeypatch, answer)
    response = client.get("/stats")
    assert response.status_code == 200
    return response.text


def text_of(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


STATES = {
    "zero": counts(0),
    "none-different": counts(1204),
    "some-different": counts(1204, 17),
    "unavailable": DatabaseError("down"),
}


def test_3_at_zero_the_empty_state_replaces_the_statement_and_datasheet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = page(monkeypatch, counts(0))
    text = text_of(html)

    assert "No appeals checked yet. Counts appear here after the first real check." in text
    assert "Checks run" not in text and "appeals checked." not in text
    assert html.count("Check an appeal") == 1
    assert re.search(r'<a class="button" href="/#check">Check an appeal</a>', html)
    assert "<svg" not in html


@pytest.mark.parametrize(
    ("state", "hole"), [("zero", 1), ("unavailable", 1), ("none-different", 0)]
)
def test_the_wall_has_an_empty_place_while_there_are_no_counts_and_is_never_red(
    monkeypatch: pytest.MonkeyPatch, state: str, hole: int
) -> None:
    """T5.13: nothing is wrong with an empty page, so it holds no red tile."""
    html = page(monkeypatch, STATES[state])

    assert len(re.findall(r'src="/static/w\w+-hole\.webp"', html)) == hole
    assert re.search(r'src="/static/w\w+\.webp"', html) and "-red.webp" not in html


def test_4_a_thousands_comma_and_none_so_far(monkeypatch: pytest.MonkeyPatch) -> None:
    text = text_of(page(monkeypatch, counts(1204)))

    assert (
        "1,204 appeals checked. None so far matched a verified fundraiser with different"
        " payment details." in text
    )


def test_the_statement_is_the_total_with_its_meaning_smaller_under_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T5.10: the number is the largest thing on the page, and its meaning stands under it."""
    html = page(monkeypatch, counts(1204, 17))

    assert re.search(
        r'<h1 class="headline"><strong class="total">1,204</strong> appeals checked\.\s*'
        r'<span class="lede body-lg">17 matched',
        html,
    )


def test_5_one_appeal_is_singular(monkeypatch: pytest.MonkeyPatch) -> None:
    text = text_of(page(monkeypatch, counts(1, 1)))

    assert (
        "1 appeal checked. 1 matched a verified fundraiser but pointed somewhere else to give."
        in text
    )


def test_the_datasheet_says_what_each_number_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    html = page(monkeypatch, counts(1204, 17))
    text = text_of(html)

    rows = re.findall(r'<dt>([^<]*)</dt>\s*<dd class="number">([^<]*)</dd>', html)
    assert rows == ROWS
    assert "Counts As of 14:05 UTC, 10 December 2026" in text
    assert (
        "Counts start 3 December 2026. Every check counts, so an appeal checked twice counts"
        " twice. Demo fundraisers and the example buttons are left out. We keep counts only:"
        " never the appeal, the photo or who sent it." in text
    )
    assert html.count("Check an appeal") == 1


def test_the_statement_and_the_way_back_come_first_then_the_counts_and_their_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = page(monkeypatch, counts(1204, 17))
    marks = [
        '<main class="walk stats">',
        "<h1",
        '<a class="button" href="/#check">',
        '<section class="counts"',
        "Counts start",
        '<div class="side" aria-hidden="true">',
        "</main>",
    ]
    places = [html.index(mark) for mark in marks]

    assert places == sorted(places)


def test_the_counts_are_plain_rows_with_a_hairline_between_them() -> None:
    """Plan 12.9: no heavy rule and no dots."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    rows = [line for line in css.splitlines() if ".counts" in line]

    assert rows and "var(--line) solid var(--hairline)" in "".join(rows)
    assert "dotted" not in css


def test_a_total_of_seven_digits_fits_the_narrowest_phone() -> None:
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    font = ImageFont.truetype(STATIC_DIR / "fonts" / "geist.woff2", 100)
    font.set_variation_by_axes([600])

    assert ".total { font-size: clamp(60px, 21vw, 140px); line-height: 0.9;" in tokens
    assert "--edge: 20px;" in tokens
    # Each of the nine characters stands 0.06 of the size closer to the next.
    wide = font.getlength("1,204,318") / 100 - 9 * 0.06
    for width in (320, 375):
        assert wide * max(60, 0.21 * width) <= width - 2 * 20


def test_counts_unavailable_still_answers_with_a_way_back(monkeypatch: pytest.MonkeyPatch) -> None:
    html = page(monkeypatch, DatabaseError("down"))
    text = text_of(html)

    assert "Counts are not available right now. Checking still works." in text
    assert "Checks run" not in text
    assert html.count("Check an appeal") == 1


def test_the_page_reads_one_cache_shared_by_every_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan 7.5: one StatsCache for the process, so a busy page still runs one query a minute."""
    client, query = serve(monkeypatch, counts(3))

    client.get("/stats")
    client.get("/stats")

    assert query.calls == 1


def test_the_app_serves_the_page_from_its_one_cache() -> None:
    assert isinstance(routes.stats_cache, StatsCache)
    assert main_app.url_path_for("stats") == "/stats"


def test_the_top_bar_marks_stats_as_the_current_page(monkeypatch: pytest.MonkeyPatch) -> None:
    html = page(monkeypatch, counts(3))
    shell = routes.templates.get_template("base.html").render()

    assert '<a href="/stats" aria-current="page">Stats</a>' in html
    assert '<a href="/stats">Stats</a>' in shell


@pytest.mark.parametrize("state", sorted(STATES))
def test_10_no_banned_word_in_any_state(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    assert not BANNED.search(text_of(page(monkeypatch, STATES[state])))


def test_10_no_banned_word_in_the_stats_templates() -> None:
    paths = list((routes.HERE / "templates").rglob("*.html"))

    assert paths
    for path in paths:
        assert not BANNED.search(path.read_text(encoding="utf-8")), path.name


@pytest.mark.parametrize("state", sorted(STATES))
def test_11_only_the_apps_own_assets_no_script_and_cached_a_minute(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    client, _ = serve(monkeypatch, STATES[state])
    response = client.get("/stats")

    assert response.headers["cache-control"] == "public, max-age=60"
    assert not ASSET.search(response.text)
    assert "<script" not in response.text


def test_the_stats_page_previews_with_the_share_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan 11: every page carries the share picture at the public address."""
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://amanah.example/")
    get_settings.cache_clear()
    try:
        html = page(monkeypatch, counts(0))
    finally:
        get_settings.cache_clear()

    head = html[: html.index("</head>")]
    assert head.count('<meta property="og:image" ') == 1
    assert '<meta property="og:image" content="https://amanah.example/static/share.png">' in head


STATS_DESCRIPTION = (
    "How many appeals Amanah has checked, and how many matched a verified fundraiser but "
    "pointed somewhere else to give."
)


@pytest.mark.parametrize("state", sorted(STATES))
def test_the_stats_preview_is_fixed_words_never_the_live_counts(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """Plan 11.3: WhatsApp keeps a preview for days, so a count in it would go stale."""
    client, _ = serve(monkeypatch, STATES[state])
    head = client.get("/stats").text.split("</head>")[0]

    assert '<meta property="og:title" content="Amanah: counts">' in head
    assert f'<meta property="og:description" content="{STATS_DESCRIPTION}">' in head
    assert f'<meta name="description" content="{STATS_DESCRIPTION}">' in head
    assert not BANNED.search(STATS_DESCRIPTION)
