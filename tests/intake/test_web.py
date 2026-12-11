"""T3.2 web page and result card, planner B section 4.9, with a fake pipeline on app.state."""

import base64
import io
import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape
from PIL import Image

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
from app.shared.config import MissingSecretError, get_settings
from app.shared.web import STATIC_DIR, TEMPLATES_DIR
from app.verdict import GiveKind, GiveTarget, VerdictCode, decide, render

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
PILL = re.compile(r"<[^>]*\bpill-primary\b[^>]*>")


def test_1_the_paste_page_has_one_form_one_textarea_and_one_pill(client: TestClient) -> None:
    html = client.get("/").text

    assert 'hx-post="/check"' in html and 'action="/check"' in html
    assert re.search(r'<label[^>]*for="appeal-text"', html)
    assert re.search(r'<textarea[^>]*id="appeal-text"[^>]*name="text"', html)
    assert 'accept="image/jpeg,image/png,image/webp"' in html
    assert len(PILL.findall(html)) == 1


def test_the_paste_page_counts_only_real_fundraisers(client: TestClient) -> None:
    real = sum(1 for e in load_registry() if not e.sample)

    html = client.get("/").text

    assert f'We compare it with <a href="#how">{real} real fundraisers</a> and show you' in html
    assert "volunteer vetters" not in html


def test_2_a_copy_comes_back_as_a_partial_card(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "<html" not in html
    for words in ("Different payment details", "THIS APPEAL", "VERIFIED ORIGINAL", COPIER):
        assert words in html
    assert f'href="/give/{PUBLIC}"' in html


def test_3_without_htmx_the_full_page_holds_the_same_card(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", data={"text": "Please help"}).text

    assert "<html" in html and "VERIFIED ORIGINAL" in html and f'href="/give/{PUBLIC}"' in html


def test_4_no_match_is_calm(client: TestClient) -> None:
    use(card(VerdictCode.NO_MATCH))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "That does not mean anything is wrong with it." in html
    assert "band-neutral" in html
    assert not re.search(r'class="[^"]*(signal|danger)', html)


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


@pytest.mark.parametrize("code", list(VerdictCode))
def test_10_every_card_is_clean_and_has_one_give_pill(
    client: TestClient, code: VerdictCode
) -> None:
    use(card(code))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert not BANNED.search(html)
    pills = PILL.findall(html)
    assert len(pills) == 1 and f'href="/give/{PUBLIC}"' in pills[0]
    assert html.index(f'href="/give/{PUBLIC}"') < html.index('class="rows body reasons"')


def test_11_the_copy_example_shows_the_demo_tag(client: TestClient) -> None:
    fake = use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"example": "copy"}, headers=HX).text

    ((text, paths),) = fake.calls
    assert "Demo fundraiser" in html
    assert "This is a made up fundraiser used to show how Amanah works." in html
    assert 'src="/registry-images/demo-surgery-fund/0"' in html
    assert DEMO.story_text[:60] in text and len(paths) == 1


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

    assert again.wording == shown.wording and again.give_url == GIVE_URL


def test_a_row_saved_before_give_kind_gets_the_general_give_label() -> None:
    shown = card(VerdictCode.VERIFIED_MATCH, entry=DEMO)
    again = saved_card(PUBLIC, saved_row(shown, None), load_registry())

    assert again.wording.headline == shown.wording.headline
    assert again.wording.give_subline == GENERAL_FALLBACK.detail


def test_the_different_tag_needs_a_payee(client: TestClient) -> None:
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO)
    use(Card(PUBLIC, shown.wording, shown.signals[:1], DEMO, "Please help", GIVE_URL))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert "Not found in the message" in html and "Different</span>" not in html


def scene_of(html: str) -> str:
    start = html.index('<div class="scene"')
    return html[start : html.index("</div>", start)]


def test_the_home_page_draws_one_courtyard_scene_at_dusk(client: TestClient) -> None:
    """Plan 10.3: the server draws dusk, the hour before iftar, so it works with no script."""
    html = client.get("/").text

    assert re.findall(r'<div class="scene"[^>]*>', html) == [
        '<div class="scene" data-sky="dusk" aria-hidden="true">'
    ]
    assert html.index('class="scene"') < html.index('class="headline"')
    assert "<text" not in scene_of(html)


def test_the_scene_loads_nothing_from_outside_the_page(client: TestClient) -> None:
    scene = scene_of(client.get("/").text)
    refs = re.findall(r'(?:href|src)="([^"]*)"|url\(([^)]*)\)', scene)

    assert refs
    assert all((a or b).startswith(("#", "/static/")) for a, b in refs)
    assert "http" not in scene


def test_the_sky_details_are_drawn_once_and_only_from_960_px(client: TestClient) -> None:
    """Plan 10.3: on a phone the headline fills the sky, so nothing may sit on its letters: the
    sun or moon, the lantern and the 24 night stars show only from 960 px."""
    scene = scene_of(client.get("/").text)
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert scene.count('<svg class="orb"') == 1 and scene.count('<svg class="lantern"') == 1
    assert scene.count('class="star"') == 24
    assert ".scene .lantern, .scene .orb, .scene .sky-stars { display: none; }" in css
    wide = css[css.index("@media (min-width: 960px)") :]
    assert ".scene .lantern, .scene .orb, .scene .sky-stars { display: inline; }" in wide


def test_the_result_card_replaces_the_scene(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert 'class="scene"' not in html


def test_the_lede_is_short_and_links_the_count_to_how_it_works(client: TestClient) -> None:
    """Plan 10.3: the count links to #how, whose first row says what makes a fundraiser real."""
    html = client.get("/").text
    lede = re.search(r'<p class="body-lg lede">(.*?)</p>', html, re.DOTALL)
    count = len([e for e in load_registry() if not e.sample])

    assert lede is not None
    assert lede.group(1) == (
        "Paste the message, a link or a screenshot. We compare it with"
        f' <a href="#how">{count} real fundraisers</a> and show you a safe place to give.'
    )
    assert not BANNED.search(lede.group(1))
    assert '<section id="how" class="how">' in html


def test_the_footer_credits_the_courtyard(client: TestClient) -> None:
    html = client.get("/").text

    assert "Courtyard drawn for Amanah" in html and "Pattern drawn" not in html


def _light_tokens() -> dict[str, str]:
    css = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    light = css[css.index(':root, [data-theme="light"] {') : css.index("}")]
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", light))


def _luminance(hex_colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _mix(a: str, b: str, toward_b: float) -> str:
    start = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    end = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(
        f"{round(x + (y - x) * toward_b):02x}" for x, y in zip(start, end, strict=True)
    )


@pytest.mark.parametrize(
    ("mood", "headline"), [("dawn", "ink"), ("day", "ink"), ("dusk", "on-art"), ("night", "on-art")]
)
def test_the_headline_reads_on_every_sky(mood: str, headline: str) -> None:
    """Plan 10.3: 4.5:1 on the sky's top stop, and 3:1 (large text) 55 percent of the way down
    the sky, just below the headline's last line on a phone (the sky runs the whole scene). Read
    from tokens.css, so a token change fails here."""
    tokens = _light_tokens()
    top, low = tokens[f"sky-{mood}-top"], tokens[f"sky-{mood}-low"]
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert _contrast(tokens[headline], top) >= 4.5
    assert _contrast(tokens[headline], _mix(top, low, 0.55)) >= 3
    rule = rf'\[data-sky="{mood}"\] \{{[^}}]*--scene-title: var\(--{headline}\)'
    assert re.search(rule, css), mood


def test_the_screenshot_button_and_the_pill_sit_inside_the_composer(client: TestClient) -> None:
    html = client.get("/").text
    sheet, end = html.index('<div id="check" class="sheet" data-drop'), html.index("</form>")
    upload = re.search(r'<input class="visually-hidden" type="file" name="images"[^>]*>', html)

    assert upload and sheet < html.index('class="file-button') < upload.start() < end
    assert sheet < html.index('class="pill pill-primary" type="submit"') < end


def test_on_the_card_the_give_pill_comes_before_the_comparison(client: TestClient) -> None:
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


def test_the_page_loads_only_its_own_two_scripts(client: TestClient) -> None:
    """Plan 9.1: htmx and one small script of our own, both served by the app."""
    html = client.get("/").text

    sources = re.findall(r'<script src="([^"]+)"', html)
    assert sources == ["/static/htmx.min.js", "/static/app.js"]
    assert client.get("/static/app.js").status_code == 200


def copy_paying(client: TestClient, display: str) -> str:
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE)
    payee = sig(PA, NM, ENTRY.id, appeal_payee_display=display)
    use(Card(PUBLIC, shown.wording, five(payee), ENTRY, "Please help", GIVE_URL))
    return client.post("/check", data={"text": "Please help"}, headers=HX).text


def test_the_payee_rows_come_before_the_photos_with_the_difference_marked(
    client: TestClient,
) -> None:
    """Plan 9.6: like with like, so two web addresses are marked where they differ."""
    html = copy_paying(client, "example.net/fundraisers/example-surgery-fund")
    rows = html[html.index('class="payees"') : html.index('class="compare"')]

    assert "This appeal pays to" in rows and "The verified fundraiser pays to" in rows
    assert "example.<mark>net</mark>/fundraisers/example-surgery-fund" in rows
    assert "example.<mark>org</mark>/fundraisers/example-surgery-fund" in rows
    assert "Different</span>" in rows


def test_a_payee_with_markup_is_escaped_inside_its_marks(client: TestClient) -> None:
    html = copy_paying(client, "example.net/<script>alert(1)</script>")

    shown = html.replace("<mark>", "").replace("</mark>", "")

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

    assert "<mark>" not in html and "Different</span>" in html
    assert f'<dd class="small payee">{display}</dd>' in html


def checking_block(html: str) -> str:
    return html[html.index('<div id="checking"') : html.index('class="small examples"')]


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
    assert (
        html.index('id="checking"') < html.index('class="small examples"') < html.index("</form>")
    )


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


HOW_ROW = r'<li><span class="label" aria-hidden="true">(\d\d)</span><span>(.*?)</span></li>'


def how_rows(html: str) -> list[str]:
    section = html[html.index('<section id="how"') : html.index("</section>")]
    return [text for _, text in re.findall(HOW_ROW, section, re.DOTALL)]


def test_the_how_it_works_rows_carry_figure_numbers(client: TestClient) -> None:
    """Plan 10.5: "01" to "03" in .label beside each row, hidden from screen readers, since the
    list already numbers itself."""
    html = client.get("/").text
    section = html[html.index('<section id="how"') : html.index("</section>")]

    assert [n for n, _ in re.findall(HOW_ROW, section, re.DOTALL)] == ["01", "02", "03"]
    assert section.count("<li>") == 3


def test_each_how_it_works_row_starts_with_one_bold_fact_from_code(client: TestClient) -> None:
    """Plan 9.3: the count and the time limit are rendered, never typed in."""
    real = sum(1 for e in load_registry() if not e.sample)
    rows = how_rows(client.get("/").text)

    facts = [re.match(r"<strong>(.*?)</strong>", row) for row in rows]
    assert [fact[1] if fact else None for fact in facts] == [
        f"{real} real fundraisers",
        f"Up to {CHECK_LIMIT_S} seconds",
        "No sign in",
    ]
    assert all(not BANNED.search(row) for row in rows)


def test_with_no_fundraisers_loaded_the_count_row_drops_its_number() -> None:
    html = web.templates.env.get_template("index.html").render(count=0, htmx=True)

    assert how_rows(html)[0].startswith("<strong>Real fundraisers</strong>")
    assert "<strong>0 " not in html


def test_the_examples_are_tag_buttons_after_the_main_button(client: TestClient) -> None:
    """Plan 9.4: same names and values, so the server does not change; touch targets in CSS."""
    html = client.get("/").text
    form = html[html.index("<form") : html.index("</form>")]
    chips = re.findall(
        r'<button class="tag example" type="submit" name="example" value="(\w+)">', form
    )
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert chips == ["copy", "verified", "unknown"]
    assert form.index('type="submit">Check') < form.index('class="tag example"')
    assert re.search(r"\.example \{[^}]*min-height: var\(--target-min\)", css)
    assert re.search(
        r"@media \(pointer: coarse\) \{\s*\.example \{ min-height: var\(--touch\); \}", css
    )


def test_the_reasons_sit_in_a_closed_how_we_checked_and_the_footer_stays_out(
    client: TestClient,
) -> None:
    """Plan 9.7: a native details, no script; the checked-on line is always visible."""
    shown = card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO)
    use(shown)
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    details = re.search(
        r"<details[^>]*>\s*<summary>How we checked</summary>(.*?)</details>", html, re.DOTALL
    )

    assert details and "open" not in details[0].split(">", 1)[0]
    assert all(str(escape(reason)) in details[1] for reason in shown.wording.reasons)
    assert shown.wording.footer not in details[1]
    assert html.index('class="compare"') < details.start() < html.index(shown.wording.footer)


def test_the_checking_block_tells_screen_readers_the_time_limit(client: TestClient) -> None:
    """The counter is aria-hidden, so the time promise is said once in words."""
    block = checking_block(client.get("/").text)

    assert f'<span class="visually-hidden">Up to {CHECK_LIMIT_S} seconds.</span>' in block


def test_a_check_brings_the_checking_block_into_view_without_motion_when_reduced() -> None:
    """Plan 9.5: the block sits below the composer, often under the fold, so it is scrolled to
    as little as needed; reduced motion jumps instead of gliding. Focus does not move."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    helper = script[script.index("function bringIntoView(") :]
    helper = helper[: helper.index("\n}\n")]
    assert 'scrollIntoView({ block: "nearest", behavior: reduced ? "auto" : "smooth" })' in helper
    assert 'matchMedia("(prefers-reduced-motion: reduce)").matches' in helper
    assert ".focus(" not in helper
    checking = script[script.index("htmx:beforeRequest") : script.index("htmx:afterRequest")]
    assert 'bringIntoView(counter.closest(".checking"))' in checking
    assert ".focus(" not in checking


def drop_zone(html: str) -> str:
    match = re.search(r"<div id=\"check\" class=\"sheet\"[^>]*>", html)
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


def test_adding_a_screenshot_brings_the_check_pill_back_into_view() -> None:
    """Plan 9.11: the thumbnails push the pill below the first screen at 375 by 812, so each add
    brings it back with the same reduced-motion aware scroll, and focus does not move."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    add = script[script.index("const add = (list) => {") :]
    add = add[: add.index("\n    };\n")]

    assert 'bringIntoView(zone.querySelector(".pill-primary"))' in add
    assert add.index("sync();") < add.index("bringIntoView(")
    assert ".focus(" not in add
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    assert re.search(r"\.submit \.pill \{[^}]*scroll-margin-block-end: var\(--space-3\)", css)


def test_the_script_sets_the_sky_from_the_visitors_hour() -> None:
    """Plan 10.3: dawn 5 to 8, day 8 to 17, dusk 17 to 20, night otherwise."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    sky = script[script.index("function skyFor(hour)") : script.index("function setSky")]

    assert 'hour >= 5 && hour < 8) return "dawn"' in sky
    assert 'hour >= 8 && hour < 17) return "day"' in sky
    assert 'hour >= 17 && hour < 20) return "dusk"' in sky
    assert 'return "night"' in sky
    assert "setSky(root);" in script


def test_the_screenshot_button_rings_only_for_keyboard_focus() -> None:
    """Plan 10.3: a mouse click on Add a screenshot shows no ring; Tab still does."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert ".file-button:has(:focus-visible) { outline: var(--ring) solid var(--accent);" in css
    assert ".file-button:focus-within" not in css


BAND_OF = {
    VerdictCode.COPY_DIFFERENT_PAYEE: "signal",
    VerdictCode.VERIFIED_MATCH: "success",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: "success",
    VerdictCode.REGISTERED_CHARITY: "success",
    VerdictCode.NO_MATCH: "neutral",
}


@pytest.mark.parametrize("code", list(VerdictCode))
def test_the_card_opens_with_one_icon_chip_and_the_label_in_words(
    client: TestClient, code: VerdictCode
) -> None:
    """Plan 10.4: a 48 px chip in the band's colour, the label beside it in ink, as a title."""
    shown = card(code)
    use(shown)
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    status = html[html.index('<div class="status">') : html.index('id="card-headline"')]

    assert f'class="sheet card band-{BAND_OF[code]}"' in html
    assert status.count('class="verdict-chip"') == 1
    assert f'<span class="title">{escape(shown.wording.label)}</span>' in status
    assert status.index('class="verdict-chip"') < status.index('class="title"')


@pytest.mark.parametrize(
    ("band", "icon"), [("signal", "on-art"), ("success", "on-art"), ("stone", "ink")]
)
def test_the_chip_icon_stands_out_from_its_band(band: str, icon: str) -> None:
    """WCAG 1.4.11: an icon that carries meaning needs 3:1 against its fill."""
    tokens = _light_tokens()
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")

    assert _contrast(tokens[icon], tokens[band]) >= 3
    name = {"signal": "signal", "success": "success", "stone": "neutral"}[band]
    rule = rf"\.band-{name} \.verdict-chip \{{ background: var\(--{band}\);"
    assert re.search(rule + (rf" color: var\(--{icon}\); \}}" if icon == "ink" else r" \}"), css)


def test_payment_details_is_a_spec_sheet(client: TestClient) -> None:
    html = copy_paying(client, "example.net/fundraisers/example-surgery-fund")
    sheet = html[html.index('<section class="spec"') : html.index("</section>")]

    head = '<h2 id="payees-title" class="label">Payment details</h2>'
    assert f'<div class="spec-head">{head}</div>' in sheet
    assert sheet.startswith('<section class="spec" aria-labelledby="payees-title">')
    labels = re.findall(r'<dt class="label">([^<]*)</dt>', sheet)
    assert labels == ["This appeal pays to", "The verified fundraiser pays to"]


FIG = "FIG. 1 The photo in this appeal, beside the verified original."


def test_two_photos_sit_in_one_figure_with_a_caption(client: TestClient) -> None:
    """Plan 10.4: Kiln's Feature with figure, only when both sides have a photo."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", files={"images": ("a.png", png(), "image/png")}).text
    figure = html[html.index('<figure class="figure">') : html.index("</figure>")]

    assert figure.count("<img ") == 2
    assert figure.index('alt="Photo from the appeal you pasted"') < figure.index(
        f'alt="Photo from the demo fundraiser {DEMO.name}"'
    )
    assert f'<figcaption class="label caption">{FIG}</figcaption>' in figure
    assert not BANNED.search(FIG)


def test_each_photo_in_the_figure_is_labelled_above_it(client: TestClient) -> None:
    """Plan 10.4: a donor tells two near-identical pictures apart without reading the caption."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", files={"images": ("a.png", png(), "image/png")}).text
    frame = html[html.index('<div class="frame">') : html.index("<figcaption")]
    cells = re.findall(r'<div class="cell">\s*<p class="label">([^<]*)</p>\s*<img ', frame)

    assert cells == ["This appeal", "Verified original"]


DEMO_NOTE = "This is a made up fundraiser used to show how Amanah works."


@pytest.mark.parametrize("photo", [False, True])
def test_a_demo_card_gives_its_demo_note_once(client: TestClient, photo: bool) -> None:
    """Plan 10.4: the demo line in the verdict column, not again under the photos."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    files = {"images": ("a.png", png(), "image/png")} if photo else None
    html = client.post("/check", data={"text": "Please help"}, files=files).text
    evidence = html[html.index('<div class="evidence">') : html.index("<details")]

    assert html.count(DEMO_NOTE) == 1
    assert DEMO.verified_by not in evidence


def test_a_real_entry_keeps_its_verified_by_line(client: TestClient) -> None:
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    evidence = html[html.index('<div class="evidence">') : html.index("<details")]

    assert DEMO_NOTE not in html
    assert f'<p class="small muted">{ENTRY.verified_by}</p>' in evidence


@pytest.mark.parametrize("photo", [False, True])
def test_with_a_side_missing_its_photo_the_frame_holds_quotes_and_no_caption(
    client: TestClient, photo: bool
) -> None:
    """A text appeal against a fundraiser with a photo, and a photo against one with none."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO if not photo else ENTRY))
    files = {"images": ("a.png", png(), "image/png")} if photo else None
    html = client.post("/check", data={"text": "Please help"}, files=files).text

    assert 'class="compare"' in html and "VERIFIED ORIGINAL" in html
    assert "<figure" not in html and "FIG. 1" not in html


def test_the_verdict_comes_first_then_the_evidence(client: TestClient) -> None:
    """Plan 10.4: the Split's two groups, in phone order: verdict, give, then the evidence."""
    use(card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text
    verdict = html[html.index('<div class="verdict">') : html.index('<div class="evidence">')]
    evidence = html[html.index('<div class="evidence">') :]

    assert 'id="card-headline"' in verdict and f'href="/give/{PUBLIC}"' in verdict
    assert "made up fundraiser used to show" in verdict
    assert '<section class="spec"' in evidence and 'class="compare"' in evidence
    assert "<summary>How we checked</summary>" in evidence


@pytest.mark.parametrize(
    "code", [c for c in VerdictCode if c is not VerdictCode.COPY_DIFFERENT_PAYEE]
)
def test_a_card_without_payment_details_has_nothing_to_split(
    client: TestClient, code: VerdictCode
) -> None:
    use(card(code, entry=DEMO))
    html = client.post("/check", data={"text": "Please help"}, headers=HX).text

    assert '<div class="evidence">' in html
    assert '<section class="spec"' not in html and "<figure" not in html


def test_from_960_px_only_a_card_with_payment_details_splits() -> None:
    """Plan 10.4: Kiln's Split needs content on both sides, so a card without payment details
    stays one column at the reading width, with the bigger headline."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    tokens = (STATIC_DIR / "tokens.css").read_text(encoding="utf-8")
    wide = css[css.index("@media (min-width: 960px)") :]
    evidence = "> .evidence > .spec"

    split = f".card:has({evidence}) {{ display: grid;"
    assert split + " grid-template-columns: minmax(0, 5fr) minmax(0, 7fr);" in wide
    assert not re.search(r"^\s*\.card \{", wide, re.MULTILINE)
    column = f".column:has(> #flow > .card {evidence}), .column:has(> .card {evidence})"
    assert column + " { max-width: var(--content); }" in wide
    headline = tokens[tokens.index("@media (min-width: 960px)") :]
    assert (
        ".card h1 { font-size: 44px; line-height: 1.05; font-weight: 500; letter-spacing: -1px; }"
        in headline
    )


def test_the_lantern_sways_and_the_night_stars_fade_from_960_px() -> None:
    """Plan 10.5 (Kiln principle 4): slow motion, only in the art. Phones draw neither."""
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    wide = css[css.index("@media (min-width: 960px)") :]
    wide = wide[: wide.index("\n}\n")]

    assert "@keyframes scene-sway { from { rotate: -2deg; } to { rotate: 2deg; } }" in css
    assert "@keyframes scene-twinkle { from { opacity: 1; } to { opacity: 0.5; } }" in css
    sway = "scene-sway var(--dur-drift) var(--ease-inout) infinite alternate"
    assert f".scene .sway {{ animation: {sway};" in wide
    assert ':where(.scene[data-sky="night"]) .star {' in wide and "animation: scene-twinkle" in wide
    assert "animation-play-state: var(--scene-play, running);" in css


def test_each_star_fades_on_its_own_delay(client: TestClient) -> None:
    scene = scene_of(client.get("/").text)
    stars = re.findall(r'<circle class="star" [^>]*" style="--i: (\d+)"/>', scene)

    assert sorted(map(int, stars)) == list(range(24))
    assert '<g class="sway">' in scene


def test_reduced_motion_stops_both_loops() -> None:
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    reduced = [b for b in css.split("@media (prefers-reduced-motion: reduce)")[1:]]

    assert any(
        ".scene .sway, .scene .star { animation: none; }" in b.split("\n}\n")[0] for b in reduced
    )


def test_the_scene_pauses_off_screen() -> None:
    """Plan 10.5: an IntersectionObserver sets the loops' play state, so nothing runs unseen."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    helper = script[script.index("function watchScenes(") :]
    helper = helper[: helper.index("\n}\n")]

    assert "new IntersectionObserver(" in script
    assert 'setProperty("--scene-play", entry.isIntersecting ? "running" : "paused")' in script
    assert 'within(root, ".scene")' in helper and "observe(" in helper
    set_up = script[script.index("function setUp(") :]
    assert "watchScenes(root);" in set_up[: set_up.index("\n}\n")]


# Plan 11: the tab icon and the link preview a shared result carries.
SITE = "https://amanah.example"
HOME_TITLE = "Amanah: check a donation appeal before you give"
PREVIEW_ALT = "A mosque courtyard at dusk, drawn for Amanah."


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


def home_description() -> str:
    real = sum(1 for e in load_registry() if not e.sample)
    return (
        "Paste the message, a link or a screenshot. We compare it with "
        f"{real} real fundraisers and show you a safe place to give."
    )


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

    assert lede and re.sub(r"<[^>]+>", "", lede[1]) == home_description()
    assert tags["og:title"] == [HOME_TITLE]
    assert tags["og:description"] == tags["description"] == [home_description()]


def test_a_saved_result_previews_its_label_and_headline_and_nothing_from_the_appeal(
    client: TestClient,
) -> None:
    result = card(VerdictCode.COPY_DIFFERENT_PAYEE, entry=DEMO)
    use(result)
    html = client.get(f"/result/{PUBLIC}").text
    tags = head_tags(html)
    payees = [
        re.sub(r"<[^>]+>", "", dd)
        for dd in re.findall(r'<dd class="small payee">(.*?)</dd>', html, re.DOTALL)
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
    paper = re.search(r"--paper: (#[0-9a-f]{6});", (STATIC_DIR / "tokens.css").read_text())

    assert '<link rel="icon" type="image/svg+xml" href="/static/icon.svg">' in html
    assert 'href="data:,"' not in html
    assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
    assert paper and head_tags(html)["theme-color"] == [paper[1]]
