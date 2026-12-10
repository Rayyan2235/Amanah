"""T3.2 web page and result card, planner B section 4.9, with a fake pipeline on app.state."""

import base64
import io
import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import pipeline
from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.give.router import GENERAL_FALLBACK
from app.intake import web
from app.intake.ratelimit import LIMIT, WebLimiter, web_limiter
from app.intake.web import EXAMPLES_DIR, MAX_TEXT, STATIC_DIR, Card, LivePipeline, saved_card
from app.main import app
from app.registry.loader import load_registry
from app.registry.models import RegistryEntry
from app.shared.config import MissingSecretError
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

    assert f"We compare it with {real} real fundraisers, each screened" in html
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
    textarea = re.search(r"<textarea[^>]*>", response.text)
    assert textarea is not None
    for wiring in ('aria-describedby="appeal-error"', 'aria-invalid="true"', "autofocus"):
        assert wiring in textarea.group(0)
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
    for path in (STATIC_DIR.parent / "templates").rglob("*.html"):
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


def test_the_page_names_its_icon_so_no_favicon_request_is_made(client: TestClient) -> None:
    assert '<link rel="icon" href="data:,">' in client.get("/").text


def test_the_star_strip_sits_above_the_headline(client: TestClient) -> None:
    html = client.get("/").text

    assert html.index('class="backdrop"') < html.index('class="headline"')


def test_the_screenshot_button_and_the_pill_sit_inside_the_composer(client: TestClient) -> None:
    html = client.get("/").text
    sheet, end = html.index('<div id="check" class="sheet">'), html.index("</form>")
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

    assert started and await LivePipeline(app.state.deps).saved(PUBLIC) is None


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


def reach_the_limit(client: TestClient) -> FakePipeline:
    fake = use(card(VerdictCode.NO_MATCH))
    for _ in range(LIMIT):
        client.post("/check", data={"text": "Please help"}, headers=HX)
    return fake


def test_an_htmx_refusal_sends_only_the_line_into_the_slot_under_the_textarea(
    client: TestClient,
) -> None:
    """Plan 8.3: the form is not swapped, so the pasted text and any chosen screenshot stay."""
    fake = reach_the_limit(client)

    response = client.post("/check", data={"text": "Please help"}, headers=HX)

    assert response.status_code == 429
    assert response.headers["hx-retarget"] == "#appeal-error-slot"
    assert response.headers["hx-reswap"] == "innerHTML"
    assert int(response.headers["retry-after"]) >= 1
    assert response.text.strip() == (
        '<p id="appeal-error" class="form-error small" role="alert">'
        '<span class="visually-hidden">Error: </span>'
        "Too many checks from here in a minute. Please try again shortly.</p>"
    )
    assert "<form" not in response.text and "<textarea" not in response.text
    assert not BANNED.search(response.text)
    assert len(fake.calls) == LIMIT


def test_a_plain_post_refusal_is_the_full_page_with_the_line(client: TestClient) -> None:
    reach_the_limit(client)

    response = client.post("/check", data={"text": "Please help"})
    html = response.text

    assert response.status_code == 429 and "hx-retarget" not in response.headers
    assert "<html" in html
    assert re.search(r'<textarea[^>]*aria-describedby="appeal-error"[^>]*aria-invalid="true"', html)
    assert re.search(r'<div id="appeal-error-slot"><p id="appeal-error"[^>]*role="alert"', html)
    assert "Too many checks from here in a minute. Please try again shortly." in html


def test_every_error_line_lands_in_the_one_slot_the_textarea_points_at(
    client: TestClient,
) -> None:
    """Plan 8.3: every line is #appeal-error in the slot, so the textarea's fixed
    aria-describedby is right for all of them, and a new check empties the slot."""
    html = client.get("/").text
    handlers = dict(re.findall(r'hx-on::([a-z-]+)="([^"]*)"', html))

    assert re.search(r'<textarea[^>]*aria-describedby="appeal-error"', html)
    assert '<div id="appeal-error-slot"></div>' in html
    assert "data-net-error" not in html
    assert html.count('id="appeal-error"') == 1  # only inside the template
    net = re.search(r'<template id="net-error-line">(.*?)</template>', html)
    assert net is not None
    assert net.group(1) == (
        '<p id="appeal-error" class="form-error small" role="alert">'
        '<span class="visually-hidden">Error: </span>'
        "That took too long or the connection dropped. Please try again.</p>"
    )

    clear = handlers["before-request"]
    assert "this.querySelector('#appeal-error-slot').replaceChildren()" in clear
    assert "removeAttribute('aria-invalid')" in clear
    for event in ("timeout", "send-error", "response-error"):
        shown = handlers[event]
        assert "replaceChildren(this.querySelector('#net-error-line').content" in shown
        assert "setAttribute('aria-invalid', 'true')" in shown
    refused = handlers["after-settle"]
    assert "status !== 429) return" in refused
    assert "setAttribute('aria-invalid', 'true')" in refused
    # htmx disables the pressed button during the request, which drops focus; 8.3 keeps it there.
    assert "triggeringEvent?.submitter?.focus()" in refused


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
