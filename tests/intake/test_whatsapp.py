"""Plan section 6.7 tests 1 to 8 and 17, and section 8.7 tests 10 to 12: the webhook, with no
database and no network."""

import base64
import hashlib
import hmac
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.give.router import GENERAL_FALLBACK
from app.intake.ratelimit import job_counter
from app.intake.whatsapp import job_inserter, sender_hash
from app.main import app
from app.shared.config import TWILIO_API, Settings, get_settings
from app.shared.db import DatabaseError
from app.verdict.templates import WHATSAPP_REPLIES

TOKEN = "test-auth-token"
BASE = "https://amanah.example"
URL = BASE + "/whatsapp"
NUMBER = "+447700900123"
ACCOUNT = "AC" + "0" * 32


def media_url(i: int, account: str = ACCOUNT) -> str:
    return f"{TWILIO_API}/Accounts/{account}/Messages/MM{'1' * 32}/Media/ME{i:032x}"


def twilio_signature(url: str, form: dict[str, str], token: str = TOKEN) -> str:
    """Twilio's documented scheme, written out here so the app's validator is checked against it."""
    data = url + "".join(key + form[key] for key in sorted(form))
    digest = hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


@dataclass
class Jobs:
    saved: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict[str, Any])
    earlier: int = 0
    counted: list[str] = field(default_factory=list[str])

    async def count(self, sender: str) -> int:
        """Jobs in the last minute: `earlier` stands for ones saved before the test began."""
        self.counted.append(sender)
        return self.earlier + sum(1 for who, _ in self.saved.values() if who == sender)

    async def insert(self, sid: str, sender: str, payload: dict[str, Any]) -> int | None:
        if sid in self.saved:
            return None
        self.saved[sid] = (sender, payload)
        return len(self.saved)


def settings(**changes: str) -> Settings:
    base = {
        "twilio_account_sid": ACCOUNT,
        "twilio_auth_token": TOKEN,
        "sender_hash_salt": "salt",
        "public_base_url": BASE,
        "database_url": "postgresql://tests.invalid/never-opened",
    }
    values = base | changes
    return Settings(
        twilio_account_sid=SecretStr(values["twilio_account_sid"]),
        twilio_auth_token=SecretStr(values["twilio_auth_token"]),
        sender_hash_salt=SecretStr(values["sender_hash_salt"]),
        public_base_url=values["public_base_url"],
        database_url=SecretStr(values["database_url"]),
    )


@pytest.fixture
def jobs() -> Iterator[Jobs]:
    store = Jobs()
    app.dependency_overrides[get_settings] = lambda: settings()
    app.dependency_overrides[job_inserter] = lambda: store.insert
    app.dependency_overrides[job_counter] = lambda: store.count
    yield store
    app.dependency_overrides.clear()


def form(body: str = "", sid: str = "SM0001", media: tuple[str, ...] = ()) -> dict[str, str]:
    fields = {
        "MessageSid": sid,
        "From": "whatsapp:" + NUMBER,
        "WaId": NUMBER.lstrip("+"),
        "Body": body,
        "ProfileName": "Example Person",
        "NumMedia": str(len(media)),
    }
    for i, content_type in enumerate(media):
        fields[f"MediaUrl{i}"] = media_url(i)
        fields[f"MediaContentType{i}"] = content_type
    return fields


def post(fields: dict[str, str], signature: str | None = None) -> Any:
    headers = {"content-type": "application/x-www-form-urlencoded"}
    headers["x-twilio-signature"] = (
        twilio_signature(URL, fields) if signature is None else signature
    )
    return TestClient(app).post("/whatsapp", content=urlencode(fields), headers=headers)


def message(text: str) -> str:
    return f"<Message>{text}</Message>"


APPEAL = "Please help the family. paypal.me/example-family-1"


def test_1_a_signed_appeal_with_an_image_is_queued(jobs: Jobs) -> None:
    response = post(form(APPEAL, media=("image/jpeg",)))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert message(WHATSAPP_REPLIES["checking"]) in response.text
    ((_, payload),) = jobs.saved.values()
    assert payload == {
        "reply_to": "whatsapp:" + NUMBER,
        "text": APPEAL,
        "media": [{"url": media_url(0), "content_type": "image/jpeg"}],
    }


@pytest.mark.parametrize("signature", ["wrong", ""])
def test_2_a_wrong_or_missing_signature_is_refused(jobs: Jobs, signature: str) -> None:
    response = post(form(APPEAL), signature=signature)
    assert (response.status_code, response.text) == (403, "")
    assert jobs.saved == {}


def test_a_body_that_is_not_utf_8_is_refused_like_a_bad_signature(jobs: Jobs) -> None:
    headers = {"content-type": "application/x-www-form-urlencoded", "x-twilio-signature": "x"}
    response = TestClient(app).post("/whatsapp", content=b"Body=\xff\xfe", headers=headers)
    assert (response.status_code, response.text) == (403, "")


def test_3_the_configured_url_is_checked_not_the_request_url(jobs: Jobs) -> None:
    fields = form(APPEAL)
    assert post(fields, signature=twilio_signature(URL, fields)).status_code == 200
    local = twilio_signature(f"{TestClient(app).base_url}/whatsapp", fields)
    assert post(form(APPEAL, sid="SM0002"), signature=local).status_code == 403


def test_4_a_repeated_message_is_queued_once(jobs: Jobs) -> None:
    first = post(form(APPEAL))
    second = post(form(APPEAL))
    assert message(WHATSAPP_REPLIES["checking"]) in first.text
    assert second.text.endswith("<Response/>")
    assert len(jobs.saved) == 1


def test_5_more_than_three_images_gets_the_cap_reply(jobs: Jobs) -> None:
    response = post(form(media=("image/jpeg",) * 4))
    assert message(WHATSAPP_REPLIES["too_many"]) in response.text
    assert jobs.saved == {}


def test_6_a_voice_note_gets_the_type_reply(jobs: Jobs) -> None:
    response = post(form(media=("audio/ogg",)))
    assert message(WHATSAPP_REPLIES["wrong_type"]) in response.text
    assert jobs.saved == {}


@pytest.mark.parametrize(("body", "reply"), [("", "empty"), ("  ", "empty"), ("hi", "welcome")])
def test_7_an_empty_message_or_a_greeting_is_answered_without_a_job(
    jobs: Jobs, body: str, reply: str
) -> None:
    response = post(form(body))
    assert message(WHATSAPP_REPLIES[reply]) in response.text
    assert jobs.saved == {}


@pytest.mark.parametrize(
    "unset",
    [
        "twilio_account_sid",
        "twilio_auth_token",
        "sender_hash_salt",
        "public_base_url",
        "database_url",
    ],
)
def test_8_without_its_settings_whatsapp_is_off(jobs: Jobs, unset: str) -> None:
    app.dependency_overrides[get_settings] = lambda: settings(**{unset: ""})
    response = post(form(APPEAL))
    assert (response.status_code, response.text) == (503, WHATSAPP_REPLIES["off"])


def test_17_the_sender_hash_is_salted_and_ignores_the_number_form() -> None:
    by_wa_id = sender_hash({"WaId": "447700900123"}, "salt")
    by_from = sender_hash({"From": "whatsapp:+447700900123"}, "salt")
    assert by_wa_id == by_from == sender_hash({"WaId": "447700900123"}, "salt")
    assert by_wa_id != sender_hash({"WaId": "447700900123"}, "other salt")
    assert "447700900123" not in by_wa_id


def test_the_webhook_logs_no_number_text_or_media_url(
    jobs: Jobs, caplog: pytest.LogCaptureFixture
) -> None:
    """E52: neither a saved job, a refused signature nor a quick reply logs a private value."""
    caplog.set_level(logging.DEBUG)

    post(form(APPEAL, media=("image/jpeg",)))
    post(form(APPEAL, sid="SM0002"), signature="wrong")
    post(form("hi", sid="SM0003"))

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "SM0001" in logged
    assert "signature refused" in logged
    for private in (NUMBER.lstrip("+"), APPEAL, "Messages/MM", "Example Person"):
        assert private not in logged


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/x.jpg",
        media_url(0, account="AC" + "f" * 32),
        media_url(0).replace("https://", "http://"),
        media_url(0) + "/../../../Other",
        media_url(0) + "?next=https://evil.example",
    ],
)
def test_media_anywhere_but_our_twilio_account_is_refused_with_no_job(jobs: Jobs, url: str) -> None:
    """Our Twilio credentials go with every download, so no other URL may ever be queued."""
    fields = form(APPEAL, media=("image/jpeg",))
    fields["MediaUrl0"] = url

    response = post(fields)

    assert message(WHATSAPP_REPLIES["wrong_type"]) in response.text
    assert jobs.saved == {}


def test_a_database_that_is_down_still_gets_a_reply_with_the_give_link(jobs: Jobs) -> None:
    async def down(sid: str, sender: str, payload: dict[str, Any]) -> int | None:
        raise DatabaseError("connection refused")

    app.dependency_overrides[job_inserter] = lambda: down
    response = post(form(APPEAL))

    assert response.status_code == 200
    failure = WHATSAPP_REPLIES["failure"].format(give=GENERAL_FALLBACK.url)
    assert message(failure) in response.text


def test_10_a_number_at_the_limit_gets_rate_limited_and_saves_no_job(jobs: Jobs) -> None:
    jobs.earlier = 20

    response = post(form(APPEAL))

    assert response.status_code == 200
    assert message(WHATSAPP_REPLIES["rate_limited"]) in response.text
    assert jobs.saved == {}
    assert jobs.counted == [sender_hash(form(APPEAL), "salt")]


def test_10b_one_under_the_limit_is_still_checked(jobs: Jobs) -> None:
    jobs.earlier = 19

    post(form(APPEAL))

    assert len(jobs.saved) == 1


def test_11_a_count_that_fails_skips_the_limit(
    jobs: Jobs, caplog: pytest.LogCaptureFixture
) -> None:
    async def down(sender: str) -> int:
        raise DatabaseError("connection refused")

    app.dependency_overrides[job_counter] = lambda: down
    with caplog.at_level(logging.INFO):
        response = post(form(APPEAL))

    assert response.status_code == 200
    assert len(jobs.saved) == 1
    assert "rate limit skipped after" in caplog.text
    assert NUMBER not in caplog.text


def test_12_the_limit_comes_before_the_quick_replies(jobs: Jobs) -> None:
    jobs.earlier = 20
    limited = post(form("hi"))
    jobs.earlier = 0
    welcomed = post(form("hi", sid="SM0002"))

    assert message(WHATSAPP_REPLIES["rate_limited"]) in limited.text
    assert message(WHATSAPP_REPLIES["welcome"]) in welcomed.text
    assert jobs.saved == {}


def test_a_refusal_logs_no_number(jobs: Jobs, caplog: pytest.LogCaptureFixture) -> None:
    jobs.earlier = 20
    with caplog.at_level(logging.INFO):
        post(form(APPEAL))

    assert "rate limited (whatsapp)" in caplog.text
    assert NUMBER not in caplog.text
    assert NUMBER.lstrip("+") not in caplog.text
