"""T3.2 web page and result card, planner B section 4.9, with a fake pipeline on app.state."""

import base64
import io
import json
import logging
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape
from PIL import Image, ImageFont

from app import pipeline
from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.give.router import GENERAL_FALLBACK
from app.intake import web
from app.intake.ratelimit import LIMIT, WebLimiter, web_limiter
from app.intake.web import (
    CHECK_LIMIT_S,
    EXAMPLES_DIR,
    MAX_TEXT,
    REQUEST_TIMEOUT_S,
    SHARE_TEXT,
    WHATSAPP_SHARE,
    Card,
    LivePipeline,
    saved_card,
)
from app.main import app
from app.registry.loader import load_registry
from app.registry.models import RegistryEntry
from app.shared.config import MissingSecretError, Settings, get_settings
from app.shared.web import STATIC_DIR, TEMPLATES_DIR
from app.verdict import GiveKind, GiveTarget, VerdictCode, decide, render
from eval.run_eval import RecordedHttp, recorded_extractor

IM, ST, PA, LI, CH = (
    CheckName.IMAGE,
    CheckName.STORY,
    CheckName.PAYEE,
    CheckName.LINK,
    CheckName.CHARITY,
)
M, NM, NI = Outcome.MATCHED, Outcome.NOT_MATCHED, Outcome.NO_INPUT
COPIER = "paypal.me/example-copier-1"
BANNED = re.compile(
    r"\b(scam|scammer|scams|fraud|fraudulent|fake|hoax|liar|stolen|steal|criminal)\b",
    re.IGNORECASE,
)
ENTRY = RegistryEntry.model_validate(
    {
        "id": "e1",
        "name": "Example surgery fund",
        "cause": "medical",
        "story_text": "Amina needs an operation on her eye within six weeks. " * 4,
        "official_url": "https://example.org/fundraisers/example-surgery-fund",
        "payees": ["https://example.org/fundraisers/example-surgery-fund"],
        "verified_by": "It is a made up entry for tests.",
        "verified_source_url": "https://example.org/fundraisers/example-surgery-fund",
    }
)
DEMO = next(e for e in load_registry() if e.id == "demo-surgery-fund")
WELL = next(e for e in load_registry() if e.id == "demo-water-well")
CHARITY: dict[str, EvidenceValue] = {
    "charity_name": "Example Relief Trust",
    "register_name": "Charity Commission register for England and Wales",
    "number": "1234567",
    "website": "examplerelief.example",
    "registered": True,
}


def sig(
    check: CheckName, outcome: Outcome, entry_id: str | None = None, **evidence: EvidenceValue
) -> Signal:
    return Signal(check=check, outcome=outcome, reason="test", entry_id=entry_id, evidence=evidence)


def five(*given: Signal) -> tuple[Signal, ...]:
    named = {s.check for s in given}
    return (*given, *(sig(check, NI) for check in CheckName if check not in named))


def signals_for(code: VerdictCode, entry_id: str) -> tuple[Signal, ...]:
    photo = sig(IM, M, entry_id, images_checked=1)
    return {
        VerdictCode.COPY_DIFFERENT_PAYEE: five(
            photo, sig(PA, NM, entry_id, appeal_payee_display=COPIER)
        ),
        VerdictCode.VERIFIED_MATCH: five(photo, sig(PA, M, entry_id)),
        VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: five(photo),
        VerdictCode.REGISTERED_CHARITY: five(
            Signal(check=CH, outcome=M, reason="test", evidence=CHARITY), sig(ST, NM)
        ),
        VerdictCode.NO_MATCH: five(),
    }[code]


GIVE_URL = "https://example.org/demo/give"
# The shape secrets.token_urlsafe(12) makes: what result and give links carry (E58).
PUBLIC = "aB3dE5fG7hJ9kL1m"


def card(code: VerdictCode, entry: RegistryEntry = ENTRY, public_id: str | None = PUBLIC) -> Card:
    signals = signals_for(code, entry.id)
    decision = decide(signals)
    assert decision.code is code
    kind, detail = {
        GiveTarget.ORIGINAL_PAGE: (GiveKind.ORIGINAL_PAGE, "example.org"),
        GiveTarget.CHARITY_SITE: (GiveKind.CHARITY_SITE, "examplerelief.example"),
        GiveTarget.CAUSE_CAMPAIGN: (GiveKind.CAUSE_CAMPAIGN, "Example winter appeal"),
    }[decision.give_target]
    chosen = entry if decision.entry_id == entry.id else None
    wording = render(
        decision, entry=chosen, give_kind=kind, give_detail=detail, checked_on=date(2026, 12, 10)
    )
    return Card(public_id, wording, signals, chosen, f"Please help. Send to {COPIER}", GIVE_URL)


class FakePipeline:
    def __init__(self, result: Card) -> None:
        self.result = result
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.examples: list[bool] = []
        self.files_existed: list[bool] = []
        self.looked_up: list[str] = []

    async def check(self, text: str, image_paths: tuple[str, ...], example: bool) -> Card:
        self.calls.append((text, image_paths))
        self.examples.append(example)
        self.files_existed.extend(Path(p).is_file() for p in image_paths)
        return self.result

    async def saved(self, public_id: str) -> Card | None:
        self.looked_up.append(public_id)
        return self.result if public_id == self.result.public_id else None


@pytest.fixture(scope="module")
def started() -> Iterator[TestClient]:
    """Starting the app builds the pipeline's indexes, so the module starts it once."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(started: TestClient) -> Iterator[TestClient]:
    """Each test gets its own rate limiter, so the module's many checks never reach the limit."""
    limiter = WebLimiter()
    app.dependency_overrides[web_limiter] = lambda: limiter
    app.state.pipeline = None
    yield started
    app.state.pipeline = None
    app.dependency_overrides.pop(web_limiter, None)


def use(result: Card) -> FakePipeline:
    fake = FakePipeline(result)
    app.state.pipeline = fake
    return fake


def png(size: tuple[int, int] = (64, 48)) -> bytes:
    out = io.BytesIO()
    Image.effect_noise(size, 60).convert("RGB").save(out, "PNG")
    return out.getvalue()


HX = {"HX-Request": "true"}
BUTTON = re.compile(r'<button[^>]*class="button"[^>]*>')
GIVE = re.compile(r'<a[^>]*class="button"[^>]*>')


def test_1_the_paste_page_has_one_form_one_textarea_and_one_button(client: TestClient) -> None:
    html = client.get("/").text

    assert 'hx-post="/check"' in html and 'action="/check"' in html
    assert re.search(r'<label[^>]*for="appeal-text"', html)
    assert re.search(r'<textarea[^>]*id="appeal-text"[^>]*name="text"', html)
    assert 'accept="image/jpeg,image/png,image/webp"' in html
    assert len(BUTTON.findall(html)) == 1


def test_the_paste_page_counts_only_real_fundraisers(client: TestClient) -> None:
    real = sum(1 for e in load_registry() if not e.sample)

    html = client.get("/").text

    assert how_rows(html)[0].startswith(f"<strong>{real} real fundraisers</strong>")
    assert "volunteer vetters" not in html


def test_2_a_copy_comes_back_as_a_partial_card(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "<html" not in html
    for words in ("Different payment details", "This appeal", "The original", COPIER):
        assert words in html
    assert f'href="/give/{PUBLIC}"' in html


def test_3_without_htmx_the_full_page_holds_the_same_card(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", data={"text": "Please help"}).text

    assert "<html" in html and "The original" in html and f'href="/give/{PUBLIC}"' in html


def test_4_no_match_is_calm(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "That does not mean anything is wrong with it." in html
    assert '<span class="tag neutral">No match found</span>' in html
    assert not re.search(r'class="[^"]*(differs|danger)|<mark', html)


def test_5_an_empty_form_asks_for_something_to_check(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    response = client.post("/check", data={"text": "  "}, headers=HX)

    assert response.status_code == 422
    assert "Paste a message, a link or a screenshot first." in response.text
    assert 'aria-describedby="appeal-error" autofocus' in response.text
    assert 'id="appeal-error"' in response.text


def test_6_a_9_mb_image_is_too_big(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    big = b"\xff\xd8\xff" + bytes(9 * 1024 * 1024)
    response = client.post("/check", files={"images": ("big.jpg", big, "image/jpeg")})

    assert response.status_code == 413
    assert "That screenshot is over 8 MB. Try a smaller one." in response.text


def test_7_a_text_file_named_like_a_photo_is_refused(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    response = client.post(
        "/check", files={"images": ("photo.jpg", b"just some words", "image/jpeg")}
    )

    assert response.status_code == 415
    assert "We can read JPG, PNG or WebP screenshots." in response.text


def test_a_cut_off_image_is_refused_not_a_server_error(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    whole = png((400, 300))
    response = client.post("/check", files={"images": ("cut.png", whole[:200], "image/png")})

    assert response.status_code == 415
    assert "We can read JPG, PNG or WebP screenshots." in response.text


def test_more_than_three_screenshots_are_refused(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    files = [("images", (f"{i}.png", png(), "image/png")) for i in range(4)]
    response = client.post("/check", files=files)

    assert response.status_code == 422
    assert "Add up to 3 screenshots at a time." in response.text


def test_8_the_temp_folder_is_gone_after_the_response(client: TestClient) -> None:
    fake = use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", files={"images": ("a.png", png(), "image/png")}).text

    ((_, paths),) = fake.calls
    assert fake.files_existed == [True]
    assert not Path(paths[0]).parent.exists()
    assert 'src="data:image/jpeg;base64,' in html
    assert 'alt="Photo from the appeal you pasted"' in html


def test_the_thumbnail_is_small_and_carries_no_exif(client: TestClient) -> None:
    exif = Image.Exif()
    exif[0x010F] = "Example camera"
    out = io.BytesIO()
    Image.effect_noise((1600, 1200), 60).convert("RGB").save(out, "JPEG", exif=exif)
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", files={"images": ("a.jpg", out.getvalue(), "image/jpeg")}).text

    encoded = re.search(r'src="data:image/jpeg;base64,([^"]+)"', html)
    assert encoded is not None
    thumb = Image.open(io.BytesIO(base64.b64decode(encoded.group(1))))
    assert max(thumb.size) == 480 and not thumb.getexif()


def test_9_a_saved_result_has_the_same_headline_and_no_photo(client: TestClient) -> None:
    result = card(VerdictCode.COPY_DIFFERENT_PAYEE)
    use(result)
    html = client.get(f"/result/{PUBLIC}").text

    assert result.wording.headline in html
    assert "Your photo is not stored." in html
    assert "data:image" not in html


def test_a_saved_text_appeal_says_its_message_is_not_stored(client: TestClient) -> None:
    """The text is never kept, and an empty side would read as broken."""
    told = five(sig(ST, M, ENTRY.id), sig(PA, NM, ENTRY.id, appeal_payee_display=COPIER))
    wording = card(VerdictCode.COPY_DIFFERENT_PAYEE).wording
    use(Card(PUBLIC, wording, told, ENTRY, "", GIVE_URL))
    html = client.get(f"/result/{PUBLIC}").text

    assert "Your message is not stored." in sides(html)["This appeal"]


@pytest.mark.parametrize("code", list(VerdictCode))
def test_10_every_card_is_clean_and_has_one_give_button(
    client: TestClient, code: VerdictCode
) -> None:
    use(card(code))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert not BANNED.search(html)
    buttons = GIVE.findall(html)
    assert not BUTTON.search(html) and len(buttons) == 1
    assert f'href="/give/{PUBLIC}"' in buttons[0]
    assert html.index(f'href="/give/{PUBLIC}"') < html.index('class="proof"')


def test_11_the_copy_example_says_it_is_made_up(client: TestClient) -> None:
    fake = use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=WELL))
    html = client.post("/check", data={"example": "copy"}, headers=HX).text

    ((text, paths),) = fake.calls
    assert '<span class="tag neutral">Made up example</span>' in html
    assert "Demo fundraiser" not in html
    assert "This is a made up fundraiser used to show how Amanah works." in html
    assert 'src="/registry-images/demo-water-well/0"' in html
    assert WELL.story_text in text and len(paths) == 1


ASSET = re.compile(r"""(?:src=|<link[^>]*href=|url\()\s*["']?(https?:)?//""", re.IGNORECASE)


@pytest.mark.parametrize("code", list(VerdictCode))
def test_13_every_asset_is_served_by_the_app(client: TestClient, code: VerdictCode) -> None:
    use(card(code))
    pages = [client.get("/").text, client.post("/check", data={"text": "Please help"}).text]
    styles = [path.read_text(encoding="utf-8") for path in STATIC_DIR.glob("*.css")]

    for text in pages + styles:
        assert not ASSET.search(text), ASSET.search(text)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_page_text_has_no_banned_word() -> None:
    for path in [*(web.HERE / "templates").rglob("*.html"), *TEMPLATES_DIR.rglob("*.html")]:
        assert not BANNED.search(path.read_text(encoding="utf-8")), path.name


def test_12_an_unknown_result_is_404(client: TestClient) -> None:
    fake = use(card(VerdictCode.NO_MATCH))
    response = client.get("/result/zZ9yY8xX7wW6vV5u")

    assert response.status_code == 404
    assert "We could not find that result." in response.text
    assert fake.looked_up == ["zZ9yY8xX7wW6vV5u"]


@pytest.mark.parametrize("walked", ["1", "2", "7", "999999"])
def test_a_sequential_number_is_never_looked_up(client: TestClient, walked: str) -> None:
    """E58: before public ids, /result/1, /result/2 and on read other donors' results."""
    fake = use(card(VerdictCode.NO_MATCH))
    response = client.get(f"/result/{walked}")

    assert response.status_code == 404 and "text/html" in response.headers["content-type"]
    assert "We could not find that result." in response.text
    assert fake.looked_up == []


def test_long_text_is_cut_and_the_card_says_so(client: TestClient) -> None:
    fake = use(card(VerdictCode.NO_MATCH))
    html = client.post("/check", data={"text": "a" * (MAX_TEXT + 50)}, headers=HX).text

    assert len(fake.calls[0][0]) == MAX_TEXT
    assert "We checked the first 5,000 characters." in html


def test_demo_photos_are_served_and_nothing_else(client: TestClient) -> None:
    photo = client.get("/registry-images/demo-surgery-fund/0")
    real = next(e for e in load_registry() if not e.sample)

    assert (photo.status_code, photo.headers["content-type"]) == (200, "image/jpeg")
    assert client.get("/registry-images/demo-surgery-fund/1").status_code == 404
    assert client.get(f"/registry-images/{real.id}/0").status_code == 404
    assert client.get("/registry-images/no-such-entry/0").status_code == 404


def test_examples_use_only_demo_entries_and_reserved_domains() -> None:
    demo_ids = {e.id for e in load_registry() if e.sample}
    for path in sorted(EXAMPLES_DIR.glob("*.json")):
        example = json.loads(path.read_text(encoding="utf-8"))
        hosts = {urlsplit(url).hostname for url in re.findall(r"https?://\S+", example["text"])}

        assert example["image_of"] in demo_ids | {None}, path.name
        assert hosts <= {"example.org", "example.net", "example.com"}, path.name
        assert not BANNED.search(example["text"])
    assert sorted(p.stem for p in EXAMPLES_DIR.glob("*.json")) == ["copy", "unknown", "verified"]


def test_an_unsaved_result_gives_through_the_link_itself(client: TestClient) -> None:
    use(card(VerdictCode.VERIFIED_MATCH, public_id=None))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert f'href="{GIVE_URL}"' in html
    assert "/give/" not in html and "Link to this result" not in html
    assert "data-copy" not in html and WHATSAPP_SHARE not in html


def test_only_the_example_buttons_mark_a_check_as_an_example(client: TestClient) -> None:
    fake = use(card(VerdictCode.NO_MATCH))
    client.post("/check", data={"text": "Please help"}, headers=HX)
    client.post("/check", data={"example": "unknown"}, headers=HX)

    assert fake.examples == [False, True]


def test_the_app_starts_with_the_live_pipeline() -> None:
    with TestClient(app):
        assert isinstance(app.state.pipeline, LivePipeline)
    app.state.pipeline = None


def test_the_screenshot_cap_is_the_pipelines() -> None:
    assert web.MAX_IMAGES is pipeline.MAX_IMAGES


def saved_row(shown: Card, give_kind: str | None) -> dict[str, object]:
    return {
        "signals": [signal.model_dump(mode="json") for signal in shown.signals],
        "matched_entry_id": DEMO.id,
        "give_url": GIVE_URL,
        "give_kind": give_kind,
        "give_detail": "example.org" if give_kind else None,
        "created_at": datetime(2026, 12, 10, 12, tzinfo=UTC),
    }


def test_a_saved_row_renders_the_card_it_was_saved_from() -> None:
    shown = card(VerdictCode.VERIFIED_MATCH, entry=DEMO)
    again = saved_card(PUBLIC, saved_row(shown, "original_page"), load_registry())

    assert again is not None
    assert again.wording == shown.wording and again.give_url == GIVE_URL


def test_a_row_saved_before_give_kind_gets_the_general_give_label() -> None:
    shown = card(VerdictCode.VERIFIED_MATCH, entry=DEMO)
    again = saved_card(PUBLIC, saved_row(shown, None), load_registry())

    assert again is not None
    assert again.wording.headline == shown.wording.headline
    assert again.wording.give_subline == GENERAL_FALLBACK.detail


def test_a_saved_row_whose_fundraiser_left_the_list_is_not_found() -> None:
    shown = card(VerdictCode.VERIFIED_MATCH, entry=DEMO)
    row = saved_row(shown, "original_page") | {"matched_entry_id": "no-longer-listed"}

    assert saved_card(PUBLIC, row, load_registry()) is None


def test_the_different_tag_needs_a_payee(client: TestClient) -> None:
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO)
    use(Card(PUBLIC, shown.wording, shown.signals[:1], DEMO, "Please help", GIVE_URL))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "Not found in the message" in html and "Different</strong>" not in html


LEDE = "Copies look right at a glance. Paste the appeal, and we lay it beside the original."


def test_the_lede_says_what_to_do_in_two_sentences(client: TestClient) -> None:
    html = client.get("/").text

    assert f'<p class="body-lg lede">{LEDE}</p>' in html
    assert not BANNED.search(LEDE)


def _tokens() -> dict[str, str]:
    css = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", css))


def _luminance(hex_colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


PAPERS = ("paper", "paper-raised")


@pytest.mark.parametrize(
    ("front", "back", "least"),
    [
        *[(text, paper, 4.5) for text in ("ink", "ink-soft", "green", "mark") for paper in PAPERS],
        ("on-green", "green", 4.5),
        ("on-mark", "mark", 4.5),
        ("ink", "paper-sunk", 4.5),
        ("yes-ink", "yes", 4.5),
        ("field-line", "paper-raised", 3),
        ("field-line", "paper", 3),
    ],
)
def test_the_colours_read_on_each_other(front: str, back: str, least: float) -> None:
    """Plan 12.5: 4.5 to 1 for text and 3 to 1 for the field's border, read from tokens.css, so a
    token change fails here."""
    tokens = _tokens()

    assert _contrast(tokens[front], tokens[back]) >= least


WEB_DIR = STATIC_DIR.parent
TEMPLATES = sorted(WEB_DIR.parents[1].rglob("templates/**/*.html"))
STYLES = sorted(STATIC_DIR.glob("*.css"))


@pytest.mark.parametrize("path", [*TEMPLATES, *STYLES], ids=lambda path: path.name)
def test_nothing_of_the_old_look_is_left(path: Path) -> None:
    """Plan 12.5: no capitals by style, no museum caption, no middle dot, no sky, and no row
    number. The painted desert, its sky colours and its serif went with the tiles (T5.13)."""
    text = path.read_text(encoding="utf-8")

    for gone in (
        "text-transform",
        "Fraunces",
        "Figtree",
        "ground-soft",
        "--ground",
        "FIG.",
        "\u00b7",
        "data-sky",
        "Instrument",
        "serif:",
        "--sky",
        "desert",
        "well-",
    ):
        assert gone not in text, gone
    assert not re.search(r">\s*\d\d\s*<", text)


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_no_word_in_a_template_is_written_in_capitals(path: Path) -> None:
    """Short names such as PNG, UTC and ISC stay; a word of four letters or more is shouting."""
    words = re.sub(r"<[^>]+>|\{%.*?%\}|\{\{.*?\}\}", " ", path.read_text(encoding="utf-8"))

    assert not re.findall(r"\b[A-Z]{4,}\b", words)


def test_every_token_in_tokens_css_is_read() -> None:
    """A token no rule reads is left over from an old look."""
    css = "".join(path.read_text(encoding="utf-8") for path in STYLES)

    defined = set(re.findall(r"(--[\w-]+):", css))
    assert defined and defined == set(re.findall(r"var\((--[\w-]+)", css))


def test_the_footer_says_what_it_is_for(client: TestClient) -> None:
    html = client.get("/").text

    footer = html[html.index("<footer") :]
    assert "<p>Made for BuildGood Ramadan 2026.</p>" in footer


def test_the_headline_font_is_asked_for_before_the_styles(client: TestClient) -> None:
    """The first screen is one large headline, so a late font would redraw all of it."""
    html = client.get("/").text
    font = "/static/fonts/geist.woff2"
    preload = f'<link rel="preload" href="{font}" as="font" type="font/woff2" crossorigin>'

    assert html.index(preload) < html.index('rel="stylesheet"')
    assert client.get(font).status_code == 200
    assert client.get("/static/fonts/instrument-serif.woff2").status_code == 404


def test_the_promise_ends_the_home_page_beside_a_whole_wall(client: TestClient) -> None:
    """T5.13: it is said once, and nothing on the wall behind it differs."""
    html = client.get("/").text
    ending = html[html.index("</ul>", html.index('id="how"')) : html.index("<footer")]

    assert html.count("We never accuse anyone.") == 1 and "We never accuse anyone." in ending
    assert "-red.webp" not in ending and "-hole.webp" not in ending


def test_every_part_of_a_page_starts_on_the_same_left_edge() -> None:
    """T5.9: one token holds the side edge, and nothing is centred."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    phone = css[: css.index("@media (min-width: 640px)")]

    for part in (".topbar", ".column", ".first", ".step", ".card", ".how", ".ending p", ".footer"):
        rule = re.search(rf"\n{re.escape(part)} \{{([^}}]*)\}}", phone)
        assert rule and re.search(r"padding[^;]*var\(--edge\)", rule[1]), part
        assert "center;" not in rule[1].replace("align-items: center;", ""), part


def test_every_font_the_app_declares_is_its_own_file(client: TestClient) -> None:
    """E48: no font comes from another host."""
    declared = re.findall(r'url\("([^"]+)"\)', client.get("/static/fonts.css").text)

    assert declared and all(client.get(font).status_code == 200 for font in declared)


def test_one_family_for_words_and_mono_for_addresses() -> None:
    """T5.13: Geist says everything, and Geist Mono holds addresses, so characters line up."""
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    fonts = (STATIC_DIR / "fonts.css").read_text(encoding="utf-8")

    assert re.findall(r'font-family: "?([^";]+)', fonts) == ["Geist", "Geist Mono"]
    assert re.findall(r'--font-[a-z]+: "?([^",]+)', tokens) == ["Geist", "Geist Mono"]


def test_both_buttons_sit_inside_the_sheet(client: TestClient) -> None:
    html = client.get("/").text
    sheet, end = html.index('<div class="sheet" data-drop'), html.index('class="examples"')
    upload = re.search(r'<input class="visually-hidden" type="file" name="images"[^>]*>', html)

    assert upload and sheet < html.index('class="file-button') < upload.start() < end
    assert sheet < html.index('class="button" type="submit"') < end


def test_on_the_card_the_give_button_comes_before_the_comparison(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert (
        html.index('class="heading-2"')
        < html.index(f'href="/give/{PUBLIC}"')
        < html.index('class="compare"')
    )


@pytest.mark.parametrize(
    "not_an_id", ["abc", PUBLIC + "x", PUBLIC[:-1] + "!", PUBLIC[:-1] + "\u00e9"]
)
def test_a_result_id_of_another_shape_gets_the_not_found_page(
    client: TestClient, not_an_id: str
) -> None:
    fake = use(card(VerdictCode.NO_MATCH))
    response = client.get(f"/result/{not_an_id}")

    assert response.status_code == 404 and "text/html" in response.headers["content-type"]
    assert fake.looked_up == []


@pytest.mark.anyio
async def test_a_result_with_no_database_set_up_is_not_found(
    started: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_database() -> None:
        raise MissingSecretError("database_url")

    monkeypatch.setattr(web, "connect", no_database)

    assert started and await LivePipeline(app.state.live).saved(PUBLIC) is None


def test_a_result_page_with_no_database_set_up_is_the_not_found_page(
    started: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MissingSecretError is not a DatabaseError: without DATABASE_URL this was a 500."""

    async def no_database() -> None:
        raise MissingSecretError("database_url")

    monkeypatch.setattr(web, "connect", no_database)
    response = started.get(f"/result/{PUBLIC}")

    assert response.status_code == 404 and "text/html" in response.headers["content-type"]
    assert "We could not find that result." in response.text


VISITOR = "203.0.113.9"


def test_8_the_21st_example_check_from_one_address_is_refused(client: TestClient) -> None:
    """Plan 8.7 test 8: the example buttons post to /check, so they count too. The left entry of
    X-Forwarded-For is the client's own and is ignored, so changing it gets no fresh limit."""
    fake = use(card(VerdictCode.NO_MATCH))

    responses = [
        client.post(
            "/check",
            data={"example": "copy"},
            headers={**HX, "X-Forwarded-For": f"192.0.2.{i}, {VISITOR}"},
        )
        for i in range(LIMIT + 1)
    ]

    assert [r.status_code for r in responses] == [200] * LIMIT + [429]
    assert fake.examples == [True] * LIMIT
    assert int(responses[-1].headers["retry-after"]) >= 1


def test_9_a_refusal_logs_no_address(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    use(card(VerdictCode.NO_MATCH))
    with caplog.at_level(logging.DEBUG):
        for _ in range(LIMIT + 1):
            client.post(
                "/check", data={"text": "Please help"}, headers={"X-Forwarded-For": VISITOR}
            )

    assert "rate limited (web)" in caplog.text
    assert VISITOR not in caplog.text


@pytest.mark.parametrize("headers", [HX, {}], ids=["htmx", "plain-post"])
def test_the_refusal_sits_under_the_textarea_like_other_errors(
    client: TestClient, headers: dict[str, str]
) -> None:
    fake = use(card(VerdictCode.NO_MATCH))
    for _ in range(LIMIT):
        client.post("/check", data={"text": "Please help"}, headers=HX)

    response = client.post("/check", data={"text": "Please help"}, headers=headers)
    html = response.text

    assert response.status_code == 429
    assert "Too many checks from here in a minute. Please try again shortly." in html
    assert re.search(r'<textarea[^>]*aria-invalid="true"[^>]*aria-describedby="appeal-error"', html)
    assert 'id="appeal-error"' in html and 'role="alert"' in html
    assert not BANNED.search(html)
    assert len(fake.calls) == LIMIT


def test_a_refused_check_reads_no_upload(client: TestClient) -> None:
    """The limiter runs before the body is read: a refused upload is never saved or checked."""
    fake = use(card(VerdictCode.NO_MATCH))
    for _ in range(LIMIT):
        client.post("/check", data={"text": "Please help"}, headers=HX)

    response = client.post("/check", files=[("images", ("a.png", png(), "image/png"))], headers=HX)

    assert response.status_code == 429
    assert len(fake.calls) == LIMIT and fake.files_existed == []


def test_another_address_has_its_own_limit(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    for _ in range(LIMIT):
        client.post("/check", data={"text": "Please help"}, headers={"X-Forwarded-For": VISITOR})

    other = client.post(
        "/check", data={"text": "Please help"}, headers={"X-Forwarded-For": "198.51.100.7"}
    )

    assert other.status_code == 200


def test_htmx_keeps_the_pasted_text_on_a_refusal(client: TestClient) -> None:
    """Plan 8.3: a 429 is not swapped in, so the box keeps its text. The form already holds the
    line, hidden, and shows it on a 429 with the textarea's error wiring."""
    html = client.get("/").text
    config = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", html)
    assert config is not None
    rules = json.loads(config.group(1))["responseHandling"]
    first_429 = next(rule for rule in rules if re.fullmatch(rule["code"], "429"))

    assert first_429 == {"code": "429", "swap": False, "error": True}
    line = re.search(r'<p id="rate-error"[^>]*data-rate-error hidden>(.*?)</p>', html)
    assert line is not None and web.RATE_LIMITED in line.group(1)
    assert "event.detail.xhr.status === 429" in html
    assert "box.setAttribute('aria-describedby', line.id)" in html and "box.focus()" in html
    assert not BANNED.search(line.group(1))


def test_the_textarea_points_only_at_the_line_on_show(client: TestClient) -> None:
    """Plan 8.3: a new check clears the textarea's error wiring, and every line htmx shows (a
    refusal, a dropped connection, a timeout) points the textarea at that line, never a hidden
    one left over from before."""
    html = client.get("/").text
    handlers = dict(re.findall(r'hx-on::([a-z-]+)="([^"]*)"', html))

    clear = handlers["before-request"]
    assert "removeAttribute('aria-invalid')" in clear
    assert "removeAttribute('aria-describedby')" in clear
    for event in ("timeout", "send-error"):
        assert "this.querySelector('[data-net-error]')" in handlers[event]
    for event in ("timeout", "send-error", "response-error"):
        shown = handlers[event]
        assert "line.hidden = false" in shown
        assert "box.setAttribute('aria-invalid', 'true')" in shown
        assert "box.setAttribute('aria-describedby', line.id)" in shown
    assert re.search(r'<p id="net-error"[^>]*data-net-error hidden>', html)


def shared_text(html: str) -> str:
    """The text the Share on WhatsApp link would send."""
    share = re.escape(WHATSAPP_SHARE)
    link = re.search(f'<a href="({share}[^"]*)"([^>]*)>Share on WhatsApp', html)
    assert link and 'target="_blank" rel="noopener noreferrer"' in link[2]
    return parse_qs(urlsplit(link[1].replace("&amp;", "&")).query)["text"][0]


def test_a_saved_result_offers_copy_link_and_share_on_whatsapp(client: TestClient) -> None:
    """Plan 9.8: the share text names no verdict, fundraiser or payee; only the page explains."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    url = f"{str(client.base_url).rstrip('/')}/result/{PUBLIC}"

    assert shared_text(html) == SHARE_TEXT.format(url=url)
    copy = re.search(r"<button[^>]*data-copy=[^>]*>", html)
    assert copy and f'data-copy="{url}"' in copy[0] and " hidden" in copy[0]
    assert 'type="button"' in copy[0] and 'role="status"' in html


def test_a_refused_copy_has_words_to_say_so(client: TestClient) -> None:
    """Plan 9.8: a click that does nothing reads as broken, so a refused copy says what to do."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    copy = re.search(r"<button[^>]*data-copy=[^>]*>", html)

    assert copy and 'data-failed="Could not copy. Use Link to this result."' in copy[0]
    assert not BANNED.search(copy[0])
    assert re.search(r"<span[^>]*data-copy-note[^>]*hidden[^>]*></span>", html)


def test_the_result_page_offers_the_same_link(client: TestClient) -> None:
    use(card(VerdictCode.VERIFIED_MATCH, entry=DEMO))
    html = client.get(f"/result/{PUBLIC}").text

    assert shared_text(html) == SHARE_TEXT.format(
        url=f"{str(client.base_url).rstrip('/')}/result/{PUBLIC}"
    )


def test_the_shared_link_uses_the_public_address_when_it_is_set(
    client: TestClient, public_site: None
) -> None:
    use(card(VerdictCode.VERIFIED_MATCH, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert shared_text(html) == SHARE_TEXT.format(url=f"https://amanah.example/result/{PUBLIC}")


def test_the_share_text_is_plain() -> None:
    assert not BANNED.search(SHARE_TEXT)
    assert SHARE_TEXT.count("{url}") == 1


def test_the_page_loads_only_its_own_scripts(client: TestClient) -> None:
    """Plan 9.1 and T5.13: htmx and our own two small scripts, all served by the app."""
    html = client.get("/").text

    sources = re.findall(r'<script src="([^"]+)"', html)
    assert sources == [
        "/static/htmx.min.js",
        "/static/app.js",
        "/static/story.js",
    ]
    assert all(client.get(source).status_code == 200 for source in sources)


def copy_paying(client: TestClient, display: str) -> str:
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE)
    payee = sig(PA, NM, ENTRY.id, appeal_payee_display=display)
    use(Card(PUBLIC, shown.wording, five(payee), ENTRY, "Please help", GIVE_URL))
    return client.post("/check", data={"text": "Please help"}, headers=HX).text


def pays(html: str) -> dict[str, str]:
    """Each address on the sheet by its label, without the places where a line may break."""
    found = re.findall(
        r'<h2 class="label">([^<]* pays to)</h2>(.*?</p>)', html.replace("<wbr>", ""), re.DOTALL
    )
    return dict(found)


def sides(html: str) -> dict[str, str]:
    """What stands under the addresses for each side: its photo or words, and who it is."""
    if 'class="sides"' not in html:
        return {}
    part = html[html.index('class="sides"') : html.index('class="after"')]
    found = re.findall(r'<h3 class="label">([^<]*)</h3>(.*?)(?=<h3|$)', part, re.DOTALL)
    return dict(found)


def test_both_sides_say_where_they_pay_with_the_difference_marked(client: TestClient) -> None:
    """Plans 9.6 and 12.9: like with like, so two web addresses are marked where they differ."""
    shown = pays(copy_paying(client, "example.net/fundraisers/example-surgery-fund"))
    appeal, original = "This appeal pays to", "The original pays to"

    assert list(shown) == [appeal, original]
    assert "example.<mark>net</mark>/fundraisers/example-surgery-fund" in shown[appeal]
    assert "example.<mark>org</mark>/fundraisers/example-surgery-fund" in shown[original]
    assert "Different</strong>" in shown[appeal] and "Different" not in shown[original]


def test_an_address_from_the_link_check_marks_the_two_site_names_only(client: TestClient) -> None:
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE)
    link = sig(LI, NM, ENTRY.id, worst_domain="example.net")
    use(Card(PUBLIC, shown.wording, five(link), ENTRY, "Please help", GIVE_URL))
    both = pays(client.post("/check", data={"text": "Please help"}, headers=HX).text)

    assert 'address">example.<mark>net</mark></p>' in both["This appeal pays to"]
    assert 'address">example.<mark>org</mark></p>' in both["The original pays to"]


def test_the_two_addresses_come_before_the_photos(client: TestClient) -> None:
    """T5.10: where the money goes is the proof, so it stands first and largest on the sheet."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", files=PHOTO, headers=HX).text
    photos = [html.index(APPEAL_ALT), html.index('src="/registry-images/')]

    assert len(pays(html)) == 2
    assert html.index('class="proof"') < html.rindex('class="payee address"') < min(photos)


@pytest.mark.parametrize("display", ["example.net/a", "example.net/" + "long-address/" * 5 + "end"])
def test_one_size_for_both_addresses_comes_from_the_longer_one(
    client: TestClient, display: str
) -> None:
    """T5.10: so their characters stand in columns. The page gets a number, never the text."""
    html = copy_paying(client, display)
    original = "example.org/fundraisers/example-surgery-fund"
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")

    assert re.findall(r'style="([^"]*)"', html) == [f"--chars: {max(len(display), len(original))}"]
    assert "font-size: clamp(17px, calc(100cqi / (var(--chars) * 0.602)), 48px);" in tokens


def test_a_long_address_may_break_after_a_slash(client: TestClient) -> None:
    """T5.9: a break adds no character, so a copied address stays the same."""
    html = copy_paying(client, "example.net/fundraisers/example-surgery-fund")

    for site in ("net", "org"):
        assert f"<mark>{site}</mark>/<wbr>fundraisers/<wbr>example-surgery-fund</p>" in html


def test_only_the_appeals_difference_carries_the_mark_colour(client: TestClient) -> None:
    """Plan 12.4: the appeal's changed characters sit on the mark; the original's are underlined.
    T5.13: beside the label's tag, they are the only words in red. T5.14: so is the copy example's
    tile, the same red tile its answer shows."""
    html = copy_paying(client, "example.net/fundraisers/example-surgery-fund")
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert '<strong class="label">Different</strong>' in html
    assert html.count('<div class="pays original">') == 1
    assert re.findall(r"([^{}\n]+) \{[^}]*var\(--mark\)", css) == [
        ".tile.red",
        ".tag.mark",
        ".payee mark",
    ]
    # The padding is taken back, so both addresses keep their characters in the same columns.
    assert ".payee mark { margin-inline: -0.08em; padding-inline: 0.08em;" in css
    original = re.search(r"\n\.original mark \{([^}]*)\}", css)
    assert original and "background: none;" in original[1]
    assert "text-decoration: underline " in original[1]


def test_a_payee_with_markup_is_escaped_inside_its_marks(client: TestClient) -> None:
    html = copy_paying(client, "example.net/<script>alert(1)</script>")

    shown = re.sub("</?(mark|wbr)>", "", html)

    assert "<script" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in shown


@pytest.mark.parametrize(
    "display",
    [
        "example.org/fundraisers/example-surgery-fund",
        "Example.ORG/fundraisers/example-surgery-fund",
    ],
)
def test_the_verdict_not_the_marks_decides_the_different_tag(
    client: TestClient, display: str
) -> None:
    """Plan 9.6: on a copy card the appeal's payee always carries the tag; marks only add detail."""
    html = copy_paying(client, display)

    assert "<mark>" not in html and "Different</strong>" in html
    assert f'<p class="payee address">{display}</p>' in html.replace("<wbr>", "")


def checking_block(html: str) -> str:
    return html[html.index('<div id="checking"') : html.index('class="examples"')]


def test_the_checking_line_stays_inside_its_own_block() -> None:
    """T5.9: the form has no sheet to hold it, so it ran past the left edge and over the label."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    block = re.search(r"\n\.checking\.htmx-request \{([^}]*)\}", css)

    assert block and "position: relative;" in block[1] and "overflow: clip;" in block[1]


def test_the_checking_block_names_what_is_compared_and_never_a_step_done(
    client: TestClient,
) -> None:
    """Plan 9.5: the server answers once, so nothing on the page may claim a step finished."""
    block = checking_block(client.get("/").text)
    rows = re.findall(r"<li>([^<]*)</li>", block)

    assert "We are comparing" in block
    assert rows == ["Photos", "Story", "Payment details", "Links"]
    assert not re.search(
        r"done|complete|finish|ready|\u2713|\u2714|<svg|icons/", block, re.IGNORECASE
    )
    assert not BANNED.search(block)


def test_the_counter_is_hidden_from_screen_readers_and_its_numbers_come_from_code(
    client: TestClient,
) -> None:
    html = client.get("/").text
    counter = re.search(r"<span[^>]*data-counter[^>]*>", checking_block(html))

    assert counter and 'aria-hidden="true"' in counter[0]
    assert f'data-limit="{CHECK_LIMIT_S}"' in counter[0]
    assert f'data-counting="s of up to {CHECK_LIMIT_S} s"' in counter[0]
    assert 'data-still="Still checking"' in counter[0]
    assert f"hx-request='{{\"timeout\": {REQUEST_TIMEOUT_S * 1000}}}'" in html
    assert pipeline.PipelineDeps.total_budget_s < CHECK_LIMIT_S < REQUEST_TIMEOUT_S


def test_while_checking_the_composer_stays_where_it_is(client: TestClient) -> None:
    """Plan 9.5: the checking block sits below the Check button, so nothing above it moves."""
    html = client.get("/").text

    assert html.index("<textarea") < html.index('type="submit">Check') < html.index('id="checking"')
    assert html.index('id="checking"') < html.index('class="examples"') < html.index("</form>")


def test_the_card_comes_in_with_a_view_transition_that_reduced_motion_stops(
    client: TestClient,
) -> None:
    html = client.get("/").text
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    reduced = re.findall(r"@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}", css, re.DOTALL)

    assert 'hx-swap="innerHTML transition:true"' in html
    assert any(
        "::view-transition-group(*)" in rule and "animation: none" in rule for rule in reduced
    )


def how_rows(html: str) -> list[str]:
    start = html.index('<section id="how"')
    section = html[start : html.index("</section>", start)]
    return re.findall(r"<li>(.*?)</li>", section, re.DOTALL)


def test_each_how_it_works_row_starts_with_one_bold_fact_from_code(client: TestClient) -> None:
    """Plan 9.3: the count and the time limit are rendered, never typed in."""
    real = sum(1 for e in load_registry() if not e.sample)
    html = client.get("/").text
    rows = how_rows(html)

    assert '<ul class="facts body-lg">' in html and "<ol" not in html
    facts = [re.match(r"<strong>(.*?)</strong>", row) for row in rows]
    assert [fact[1] if fact else None for fact in facts] == [
        f"{real} real fundraisers",
        f"Up to {CHECK_LIMIT_S} seconds",
        "No sign in",
    ]
    assert all(not BANNED.search(row) for row in rows)


def test_after_its_fact_each_how_it_works_row_is_whole_sentences(client: TestClient) -> None:
    """T5.10: the fact stands on a line of its own, so what follows starts with a capital."""
    rows = how_rows(client.get("/").text)
    after = [row.split("</strong>", 1)[1].strip() for row in rows]

    assert len(after) == 3
    assert all(text[0].isupper() and text.endswith(".") for text in after)


def test_with_no_fundraisers_loaded_the_count_row_drops_its_number() -> None:
    html = web.templates.env.get_template("index.html").render(count=0, htmx=True)

    assert how_rows(html)[0].startswith("<strong>Real fundraisers</strong>")
    assert "<strong>0 " not in html


def test_the_examples_are_text_buttons_after_the_sheet_inside_the_form(client: TestClient) -> None:
    """Plan 12.4: inside the form, so they work with no script and htmx sees which one was
    pressed; same names and values as before; touch targets in CSS."""
    html = client.get("/").text
    form = html[html.index("<form") : html.index("</form>")]
    line = form[form.index('<div class="examples">') :]
    examples = re.findall(
        r'<button class="example" type="submit" name="example" value="(\w+)">'
        r'<svg class="tile ?(\w*)"',
        line,
    )
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    # Each carries the tile its own answer shows: the odd one, a whole wall, a missing one.
    assert examples == [("copy", "red"), ("verified", ""), ("unknown", "hole")]
    assert " ".join(re.sub(r"<[^>]+>", "", line).split()) == (
        "Or try an example A copy A verified appeal An unknown appeal"
    )
    assert form.index('type="submit">Check') < form.index('class="example"')
    assert re.search(r"\.example \{[^}]*min-height: var\(--touch\)", css)


def test_the_legend_shows_the_three_walls_an_answer_can_have(client: TestClient) -> None:
    """T5.14: one odd tile, a whole wall and an empty place, each with its meaning in words."""
    html = client.get("/").text
    legend = html[html.index('<section class="legend">') : html.index('<section id="how"')]
    rows = re.findall(r"<li>(.*?)</li>", legend)

    assert [re.findall(r"wall-(\w+)\.webp", row) for row in rows] == [["red"], [], ["hole"]]
    assert re.findall(r"<strong>(.*?)</strong>", legend) == [
        "One red tile",
        "A whole wall",
        "An empty place",
    ]
    assert "That does not mean anything is wrong." in rows[2]
    assert not BANNED.search(legend)


@pytest.mark.parametrize("code", list(VerdictCode))
def test_the_reasons_stand_open_under_how_we_checked(client: TestClient, code: VerdictCode) -> None:
    """T5.10: the sheet keeps them off the first phone screen, so nothing has to fold."""
    shown = card(code)
    use(shown)
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    start = html.index("How we checked</h2>")
    reasons = html[start : html.index("</ul>", start)]

    assert "<details" not in html and html.count("How we checked") == 1
    assert all(str(escape(reason)) in reasons for reason in shown.wording.reasons)
    assert html.index(str(escape(shown.wording.footer))) > start


def test_the_checking_block_tells_screen_readers_the_time_limit(client: TestClient) -> None:
    """The counter is aria-hidden, so the time promise is said once in words."""
    block = checking_block(client.get("/").text)

    assert f'<span class="visually-hidden">Up to {CHECK_LIMIT_S} seconds.</span>' in block


def test_a_check_brings_the_checking_block_into_view_without_motion_when_reduced() -> None:
    """Plan 9.5: the block sits below the composer, often under the fold, so it is scrolled to
    as little as needed; motion off jumps instead of gliding. Focus does not move."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    helper = script[script.index("function bringIntoView(") :]
    helper = helper[: helper.index("\n}\n")]
    assert 'scrollIntoView({ block: "nearest", behavior: moves ? "smooth" : "auto" })' in helper
    assert 'matchMedia("(prefers-reduced-motion: no-preference)").matches' in helper
    assert ".focus(" not in helper
    checking = script[script.index("htmx:beforeRequest") : script.index("htmx:afterRequest")]
    assert 'bringIntoView(counter.closest(".checking"))' in checking
    assert ".focus(" not in checking


def drop_zone(html: str) -> str:
    match = re.search(r'<div class="sheet" data-drop[^>]*>', html)
    assert match
    return match[0]


def test_the_composer_refuses_files_with_the_servers_own_words_and_limits(
    client: TestClient,
) -> None:
    """Plan 9.2: the page refuses what the server would, in the same words; the server stays the
    rule. The numbers come from code, never from copy."""
    zone = drop_zone(client.get("/").text)

    assert f'data-max-files="{web.MAX_IMAGES}"' in zone
    assert f'data-max-bytes="{web.MAX_BYTES}"' in zone
    for words in (web.TOO_MANY_IMAGES, web.TOO_LARGE, web.WRONG_FORMAT):
        assert f'="{words}"' in zone and not BANNED.search(words)
    assert web.TOO_MANY_IMAGES == "Add up to 3 screenshots at a time."


def test_the_native_file_input_stays_for_keyboard_and_no_script_use(client: TestClient) -> None:
    html = client.get("/").text

    assert re.search(r'<input class="visually-hidden" type="file" name="images"[^>]*multiple', html)
    assert re.search(r'<ul class="thumbs" data-thumbs></ul>', html)
    assert re.search(
        r'<p class="drop-hint label" data-drop-hint hidden>Drop the screenshot here</p>', html
    )
    assert re.search(
        r'<p id="file-error" class="form-error small" role="alert" data-file-error hidden>', html
    )
    assert (
        "[data-file-error]"
        in dict(re.findall(r'hx-on::([a-z-]+)="([^"]*)"', html))["before-request"]
    )


def test_the_script_builds_thumbnails_without_markup_and_frees_their_urls() -> None:
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "innerHTML" not in script and "insertAdjacentHTML" not in script
    assert "URL.createObjectURL" in script and "URL.revokeObjectURL" in script
    assert "new DataTransfer()" in script


def test_app_css_holds_no_raw_pixel_values() -> None:
    """Kiln: sizes live in tokens.css. A media query's width cannot be a variable, so it is left."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    rules = re.sub(r"@media[^{]*", "", re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL))

    assert not re.findall(r"\d+px", rules)


def test_a_file_dropped_beside_the_sheet_never_replaces_the_page() -> None:
    """Planner B on #75: a near miss would make the browser open the image and lose the typed
    text. Outside the sheet, file drags are cancelled and nothing else happens."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    guard = re.search(r'\["dragover", "drop"\]\.forEach\(.*?\n\}\);', script, re.DOTALL)

    assert guard and "document.addEventListener(type" in guard[0]
    assert 'types.includes("Files")' in guard[0] and 'closest?.("[data-drop]")' in guard[0]
    assert "event.preventDefault()" in guard[0]


def test_files_with_the_same_name_get_their_position_in_both_names() -> None:
    """Two pasted screenshots are both image.png; each Remove button and the names line add the
    position, so "Remove image.png (2)" differs from "Remove image.png (1)". The behaviour is
    proved in Chrome; here both places must use the one naming rule."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "const shownNames = (list) =>" in script
    assert "`${file.name} (${index + 1})`" in script
    assert 'names.textContent = shown.join(", ")' in script
    assert "`${zone.dataset.remove} ${shown[index]}`" in script


def test_the_check_button_is_the_one_disabled_while_a_check_runs(client: TestClient) -> None:
    """With a screenshot added, the form's first button is the thumbnail's Remove, so htmx must
    look for the first submit button. Otherwise quick clicks send the same check twice."""
    html = client.get("/").text
    form = html[html.index('<form id="check"') : html.index("</form>")]

    assert """hx-disabled-elt="find button[type='submit']\"""" in form
    first_submit = re.search(r'<button[^>]*type="submit"[^>]*>([^<]*)<', form)
    assert first_submit and first_submit[1] == "Check this appeal"
    assert 'remove.type = "button"' in (STATIC_DIR / "app.js").read_text(encoding="utf-8")


def test_adding_a_screenshot_brings_the_check_button_back_into_view() -> None:
    """Plan 9.11: the thumbnails push the button below the first screen at 375 by 812, so each add
    brings it back with the same reduced-motion aware scroll, and focus does not move."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    add = script[script.index("const add = (list) => {") :]
    add = add[: add.index("\n    };\n")]

    assert 'bringIntoView(zone.querySelector(".button"))' in add
    assert add.index("sync();") < add.index("bringIntoView(")
    assert ".focus(" not in add
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert re.search(
        r"\.composer-actions \.button \{[^}]*scroll-margin-block-end: var\(--space-3\)", css
    )


def test_the_screenshot_button_rings_only_for_keyboard_focus() -> None:
    """Plan 10.3: a mouse click on Add a screenshot shows no ring; Tab still does."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert ".file-button:has(:focus-visible) { outline: var(--ring) solid var(--green);" in css
    assert ".file-button:focus-within" not in css


TONE_OF = {
    VerdictCode.COPY_DIFFERENT_PAYEE: "mark",
    VerdictCode.VERIFIED_MATCH: "success",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: "success",
    VerdictCode.REGISTERED_CHARITY: "success",
    VerdictCode.NO_MATCH: "neutral",
}


@pytest.mark.parametrize("code", list(VerdictCode))
def test_the_card_says_its_label_as_a_tag_under_the_verdict(
    client: TestClient, code: VerdictCode
) -> None:
    """Plan 13.7: the label in words, between the headline and the give button, because nothing
    small stands above a heading. No icon, no band, no white sheet."""
    shown = card(code)
    use(shown)
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    status = html[html.index('id="card-headline"') : html.index('class="give"')]

    assert f'<span class="tag {TONE_OF[code]}">{escape(shown.wording.label)}</span>' in status
    assert "Made up example" not in status
    assert "<svg" not in html and 'class="sheet' not in html and "band-" not in html


def test_the_longest_headline_leaves_the_give_button_on_the_first_phone_screen() -> None:
    """A match names the fundraiser and who verified it, which can take over 200 characters. Every
    real fundraiser's headline is broken into lines here by the app's own font."""
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    assert "\n.card h1 { font-size: 32px; line-height: 1.05; letter-spacing: -0.045em; }" in tokens
    font = ImageFont.truetype(STATIC_DIR / "fonts" / "geist.woff2", 32)
    font.set_variation_by_axes([600])

    def lines(headline: str) -> int:
        count, line = 1, ""
        for word in headline.split():
            longer = f"{line} {word}".strip()
            if font.getlength(longer) - 0.045 * 32 * len(longer) > 375 - 2 * 20:
                count, line = count + 1, word
            else:
                line = longer
        return count

    most = max(
        lines(card(code, entry=entry).wording.headline)
        for entry in load_registry()
        for code in VerdictCode
    )

    # The bar and the space under it, two rows of tags, the lines, the gaps, and the button.
    assert 60 + 16 + 64 + 16 + most * 33.6 + 24 + 56 <= 812


def test_each_tag_colour_has_its_own_words_colour() -> None:
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    for tone, front, back in (
        ("mark", "on-mark", "mark"),
        ("success", "yes-ink", "yes"),
        ("neutral", "ink", "paper-sunk"),
    ):
        assert f".tag.{tone} {{ color: var(--{front}); background: var(--{back}); }}" in css


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("code", list(VerdictCode))
@pytest.mark.parametrize("entry", [ENTRY, DEMO], ids=["real", "made up"])
def test_every_word_of_the_verdict_is_on_the_card(
    client: TestClient, code: VerdictCode, entry: RegistryEntry, saved: bool
) -> None:
    """Plan 12.9: the new look drops no sentence that the templates layer wrote."""
    shown = card(code, entry=entry)
    use(shown)
    if saved:
        html = client.get(f"/result/{PUBLIC}").text
    else:
        html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    w = shown.wording

    said = (w.label, w.headline, *w.reasons, w.tips_heading, *w.tips, w.give_label)
    for line in (*said, w.give_subline, w.footer):
        assert line is None or str(escape(line)) in html, line
    links = ("Check another appeal", "Link to this result", "Copy link", "Share on WhatsApp")
    assert all(f">{link}" in html for link in links)


PHOTO = {"images": ("a.png", png(), "image/png")}
APPEAL_ALT = 'alt="Photo from the appeal you pasted"'


def test_a_photo_appeal_shows_both_photos_one_on_each_side(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    shown = sides(client.post("/check", files=PHOTO).text)

    assert shown["This appeal"].count("<img ") == shown["The original"].count("<img ") == 1
    assert APPEAL_ALT in shown["This appeal"]
    assert f'alt="Photo from the demo fundraiser {DEMO.name}"' in shown["The original"]
    assert DEMO.name in re.sub(r"<[^>]+>", "", shown["The original"])


def test_without_a_photo_the_appeals_side_holds_its_own_words(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    shown = sides(client.post("/check", data={"text": "Please help"}, headers=HX).text)

    assert "<img" not in shown["This appeal"]
    assert f"Please help. Send to {COPIER}</blockquote>" in shown["This appeal"]


@pytest.mark.parametrize("code", [c for c in VerdictCode if "VERIFIED" in c or "COPY" in c])
def test_a_real_entry_shows_its_words_and_never_its_photo(
    client: TestClient, code: VerdictCode
) -> None:
    """E20: a real fundraiser's picture is not ours to show, even if a file were here."""
    entry = ENTRY.model_copy(update={"images": DEMO.images})
    use(card(code, entry=entry))
    html = client.post("/check", files=PHOTO, headers=HX).text
    original = sides(html)["The original"]

    assert "<img" not in original and "registry-images" not in html
    quote = re.search(r"<blockquote[^>]*>(.*?)</blockquote>", original)
    assert quote and quote[1].endswith("…") and len(quote[1]) <= 141
    assert ENTRY.name in original and ENTRY.verified_by in original


@pytest.mark.parametrize(
    "code", [VerdictCode.VERIFIED_MATCH, VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL]
)
def test_a_match_shows_the_original_alone(client: TestClient, code: VerdictCode) -> None:
    """Plan 12.9: its name, who verified it and where it pays, with nothing marked."""
    use(card(code))
    html = client.post("/check", files=PHOTO, headers=HX).text

    assert list(sides(html)) == ["The original"]
    assert list(pays(html)) == ["The original pays to"]
    assert "example.org/fundraisers/example-surgery-fund" in pays(html)["The original pays to"]
    assert "<mark>" not in html and "Different" not in html and APPEAL_ALT not in html


@pytest.mark.parametrize(
    ("code", "heading"),
    [(VerdictCode.REGISTERED_CHARITY, "How we checked"), (VerdictCode.NO_MATCH, "Before you give")],
)
def test_with_no_fundraiser_the_answer_holds_no_address_and_no_photo(
    client: TestClient, code: VerdictCode, heading: str
) -> None:
    """The wall is the one picture, and what stands first under it is what the check can say."""
    use(card(code, entry=DEMO))
    html = client.post("/check", files=PHOTO, headers=HX).text
    rest = html[html.index('class="rest"') :]

    assert pays(html) == sides(html) == {} and "--chars" not in html
    assert APPEAL_ALT not in html and "registry-images" not in html
    assert re.findall(r'<h2 class="heading-2">([^<]*)', rest)[0].startswith(heading)


DEMO_NOTE = "This is a made up fundraiser used to show how Amanah works."


@pytest.mark.parametrize("photo", [False, True])
def test_a_demo_card_says_it_is_made_up_once(client: TestClient, photo: bool) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, files=PHOTO if photo else None).text
    result = html[html.index('<div class="card') : html.index("</main>")]

    assert result.count(DEMO_NOTE) == result.count(">Made up example</span>") == 1
    assert DEMO.verified_by not in sides(html)["The original"]


def test_the_verdict_comes_first_then_the_proof_then_the_rest(client: TestClient) -> None:
    """The order a phone shows and a screen reader reads. The label is the one exception: it stands
    above the headline on the screen and comes after it here, as focus lands on the headline."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    marks = ['class="verdict"', 'class="proof"', "How we checked</h2>", 'class="sides"', DEMO_NOTE]
    places = [html.index(mark) for mark in marks]

    assert places == sorted(places)
    verdict = html[places[0] : places[1]]
    assert 'id="card-headline"' in verdict and f'href="/give/{PUBLIC}"' in verdict
    assert verdict.index("</h1>") < verdict.index(">Made up example</span>")


WALLS = {
    VerdictCode.COPY_DIFFERENT_PAYEE: (1, 0),
    VerdictCode.VERIFIED_MATCH: (0, 0),
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: (0, 0),
    VerdictCode.REGISTERED_CHARITY: (0, 0),
    VerdictCode.NO_MATCH: (0, 1),
}


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("code", list(VerdictCode))
def test_the_wall_says_what_the_check_found(
    client: TestClient, code: VerdictCode, saved: bool
) -> None:
    """T5.13: one red tile where one thing differs, an empty place where we have no piece, and a
    whole wall where all of it matches. Red on "No match found" would accuse."""
    use(card(code))
    if saved:
        html = client.get(f"/result/{PUBLIC}").text
    else:
        html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    red, hole = WALLS[code]
    assert html.count('src="/static/wide-red.webp"') == red
    assert html.count('src="/static/wide-hole.webp"') == hole
    assert html.count('src="/static/wide.webp"') == (2 if red else 1)
    assert "/static/wall" not in html
    for wall in re.findall(r'<img[^>]*src="/static/wide[^>]*>', html):
        assert 'alt=""' in wall, "the words say it, so the wall adds nothing to read"


def test_a_missing_result_has_an_empty_place_and_never_a_red_tile(client: TestClient) -> None:
    html = client.get("/result/1").text

    assert html.count('src="/static/wall-hole.webp"') == 1 and "-red.webp" not in html


def test_every_link_that_offers_a_check_leads_to_the_form(client: TestClient) -> None:
    """A shared result is often a first visit, and "/" alone would open on the story."""
    use(card(VerdictCode.VERIFIED_MATCH))
    fresh = client.post("/check", data={"text": "Please help"}, headers=HX).text
    saved = client.get(f"/result/{PUBLIC}").text
    missing = client.get("/result/" + "x" * 16).text

    assert all('<a href="/#check">Check another appeal</a>' in html for html in (fresh, saved))
    assert '<a class="button" href="/#check">Check an appeal</a>' in missing


def test_a_shared_result_takes_the_page_with_no_story(client: TestClient) -> None:
    use(card(VerdictCode.VERIFIED_MATCH))
    html = client.get(f"/result/{PUBLIC}").text

    assert '<main class="result">' in html and 'class="walk' not in html
    assert 'id="flow"' not in html and "story.js" not in html


@pytest.mark.parametrize("model", [None, recorded_extractor("")], ids=["model down", "model up"])
@pytest.mark.parametrize(
    ("name", "label", "labels"),
    [
        ("copy", "Different payment details", ["This appeal", "The original"]),
        ("verified", "Matches a verified fundraiser", ["The original"]),
    ],
)
def test_an_example_gives_its_card_through_the_real_checks(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    model: pipeline.LlmExtractor | None,
    name: str,
    label: str,
    labels: list[str],
) -> None:
    deps = replace(
        pipeline.build_deps(Settings(), load_registry(), RecordedHttp()), extract_llm=model
    )
    monkeypatch.setattr(
        app.state, "pipeline", LivePipeline(pipeline.LiveDeps(deps, lambda _: deps))
    )
    html = client.post("/check", data={"example": name}, headers=HX).text
    marked = pays(html).get("This appeal pays to", "example.<mark>")

    assert f">{label}</span>" in html and list(sides(html)) == labels
    assert "example.<mark>" in marked


# Plan 11: the tab icon and the link preview a shared result carries.
SITE = "https://amanah.example"
HOME_TITLE = "Amanah: check a donation appeal before you give"
PREVIEW_ALT = (
    "Before you give, check the appeal. A wall of green, blue and white tiles with one red tile."
)


@pytest.fixture
def public_site(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PUBLIC_BASE_URL", f"{SITE}/")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def head_tags(html: str) -> dict[str, list[str]]:
    head = html[: html.index("</head>")]
    found: dict[str, list[str]] = {}
    for key, value in re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)">', head):
        found.setdefault(key, []).append(unescape(value))
    return found


def test_every_page_previews_with_the_share_picture_at_the_public_address(
    client: TestClient, public_site: None
) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    for path in ("/", f"/result/{PUBLIC}", "/result/1"):
        tags = head_tags(client.get(path).text)

        assert tags["og:image"] == [f"{SITE}/static/share.png"], path
        assert tags["og:site_name"] == ["Amanah"]
        assert tags["og:type"] == ["website"]
        assert tags["og:image:width"] == ["1200"] and tags["og:image:height"] == ["630"]
        assert tags["og:image:alt"] == [PREVIEW_ALT]
        assert tags["twitter:card"] == ["summary_large_image"]


def test_without_a_public_address_the_picture_uses_this_request_s(client: TestClient) -> None:
    tags = head_tags(client.get("/").text)

    assert tags["og:image"] == [f"{str(client.base_url).rstrip('/')}/static/share.png"]


def test_the_home_preview_is_its_title_and_the_lede_word_for_word(client: TestClient) -> None:
    html = client.get("/").text
    tags = head_tags(html)
    lede = re.search(r'<p class="body-lg lede">(.*?)</p>', html, re.DOTALL)

    assert lede and re.sub(r"<[^>]+>", "", lede[1]) == LEDE
    assert tags["og:title"] == [HOME_TITLE]
    assert tags["og:description"] == tags["description"] == [LEDE]


def test_a_saved_result_previews_its_label_and_headline_and_nothing_from_the_appeal(
    client: TestClient,
) -> None:
    result = card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO)
    use(result)
    html = client.get(f"/result/{PUBLIC}").text
    tags = head_tags(html)
    payees = [
        re.sub(r"<[^>]+>", "", dd)
        for dd in re.findall(r'<p class="payee address">(.*?)</p>', html, re.DOTALL)
    ]
    head = html[: html.index("</head>")]

    assert tags["og:title"] == [result.wording.label]
    assert tags["og:description"] == tags["description"] == [result.wording.headline]
    assert len(payees) == 2 and all(payees)
    for appeal_detail in (*payees, COPIER, GIVE_URL, "/registry-images/", "paypal"):
        assert appeal_detail not in head


def test_the_missing_result_page_carries_the_home_tags(client: TestClient) -> None:
    missing = head_tags(client.get("/result/1").text)
    home = head_tags(client.get("/").text)

    assert missing == home


@pytest.mark.parametrize("code", list(VerdictCode))
def test_no_banned_word_in_any_preview(client: TestClient, code: VerdictCode) -> None:
    use(card(code, entry=DEMO))
    for path in ("/", f"/result/{PUBLIC}"):
        tags = head_tags(client.get(path).text)
        assert not BANNED.search(" ".join(v for values in tags.values() for v in values))


def test_the_tab_shows_the_icon_and_the_paper_colour(client: TestClient) -> None:
    """The page names its own icon, so the browser never asks for a missing /favicon.ico."""
    html = client.get("/").text
    icon = client.get("/static/icon.svg")

    assert '<link rel="icon" type="image/svg+xml" href="/static/icon.svg">' in html
    assert 'href="data:,"' not in html
    assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
    assert head_tags(html)["theme-color"] == [_tokens()["paper"]]
