"""Where our Twilio credentials may go: only Twilio's media URL for our account, never its CDN."""

from dataclasses import dataclass, field

import pytest
from pydantic import SecretStr

from app.jobs.twilio import MAX_MEDIA_BYTES, RestTwilio, TwilioError
from app.shared.config import TWILIO_API, Settings
from app.shared.http import FetchResult

pytestmark = pytest.mark.anyio

ACCOUNT = "AC" + "0" * 32
MEDIA = f"{TWILIO_API}/Accounts/{ACCOUNT}/Messages/MM{'1' * 32}/Media/ME{'2' * 32}"
CDN = "https://cdn.example/media/abc.jpg"
SETTINGS = Settings(
    twilio_account_sid=SecretStr(ACCOUNT),
    twilio_auth_token=SecretStr("test-auth-token"),
    twilio_whatsapp_from=SecretStr("whatsapp:+14155238886"),
)


@dataclass
class AuthGet:
    answer: tuple[int, str | None, bytes]
    calls: list[tuple[str, tuple[str, str]]] = field(
        default_factory=list[tuple[str, tuple[str, str]]]
    )

    async def __call__(self, url: str, auth: tuple[str, str]) -> tuple[int, str | None, bytes]:
        self.calls.append((url, auth))
        return self.answer


@dataclass
class Public:
    """Stands in for PublicHttp, which takes no credentials at all."""

    body: bytes = b"image bytes"
    status: int = 200
    urls: list[str] = field(default_factory=list[str])

    async def fetch_public(self, url: str) -> FetchResult:
        self.urls.append(url)
        return FetchResult(status=self.status, url=url, hops=(url,), body=self.body)


def rest(auth_get: AuthGet, public: Public) -> RestTwilio:
    return RestTwilio(SETTINGS, auth_get=auth_get, public=public)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/x.jpg",
        MEDIA.replace(ACCOUNT, "AC" + "f" * 32),
        MEDIA.replace("https://", "http://"),
        MEDIA + "/../../Calls.json",
    ],
)
async def test_a_url_off_our_twilio_account_gets_no_request_at_all(url: str) -> None:
    auth_get, public = AuthGet((200, None, b"x")), Public()

    with pytest.raises(TwilioError):
        await rest(auth_get, public).download_media(url)

    assert (auth_get.calls, public.urls) == ([], [])


async def test_the_redirect_to_the_cdn_is_fetched_without_credentials() -> None:
    auth_get, public = AuthGet((307, CDN, b"")), Public()

    assert await rest(auth_get, public).download_media(MEDIA) == b"image bytes"

    assert auth_get.calls == [(MEDIA, (ACCOUNT, "test-auth-token"))]
    assert public.urls == [CDN]


async def test_a_relative_redirect_is_joined_to_twilio_and_still_has_no_credentials() -> None:
    auth_get, public = AuthGet((302, "/cdn/abc.jpg", b"")), Public()

    await rest(auth_get, public).download_media(MEDIA)

    assert public.urls == [f"{TWILIO_API.split('/2010')[0]}/cdn/abc.jpg"]


async def test_media_served_directly_is_returned() -> None:
    auth_get, public = AuthGet((200, None, b"direct")), Public()
    assert await rest(auth_get, public).download_media(MEDIA) == b"direct"
    assert public.urls == []


@pytest.mark.parametrize(
    ("auth_answer", "cdn_status", "status"),
    [((404, None, b""), 200, 404), ((307, CDN, b""), 403, 403)],
)
async def test_an_error_status_on_either_hop_raises(
    auth_answer: tuple[int, str | None, bytes], cdn_status: int, status: int
) -> None:
    with pytest.raises(TwilioError) as raised:
        await rest(AuthGet(auth_answer), Public(status=cdn_status)).download_media(MEDIA)
    assert raised.value.status == status


async def test_media_over_the_cap_is_refused_on_the_cdn_hop() -> None:
    too_big = Public(body=b"x" * (MAX_MEDIA_BYTES + 1))
    with pytest.raises(ValueError, match="media over"):
        await rest(AuthGet((307, CDN, b"")), too_big).download_media(MEDIA)
