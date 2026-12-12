"""Twilio's REST API for the WhatsApp worker: media download, send and delete (section 6.4).

The twilio package is only for the webhook's signature check, so these are plain HTTP calls.
"""

from collections.abc import Awaitable, Callable
from typing import Any, Protocol
from urllib.parse import urljoin

from app.pipeline import settle
from app.shared.config import TWILIO_API, Settings
from app.shared.http import REDIRECT_CODES, HttpClient, PublicHttp, new_client

API = TWILIO_API + "/Accounts/{sid}"
MAX_MEDIA_BYTES = 8_000_000

# One GET with our credentials and no redirect followed: status, Location header, body.
AuthGet = Callable[[str, tuple[str, str]], Awaitable[tuple[int, str | None, bytes]]]


class TwilioError(Exception):
    """Twilio answered an error status, or could not be reached (status None)."""

    def __init__(self, status: int | None) -> None:
        super().__init__(f"twilio answered {status}")
        self.status = status

    @property
    def retryable(self) -> bool:
        return self.status is None or self.status >= 500


class TwilioApi(Protocol):
    async def download_media(self, url: str) -> bytes: ...

    async def send_message(self, to: str, body: str) -> None: ...

    async def delete_message(self, message_sid: str) -> None: ...


class RestTwilio:
    def __init__(
        self,
        settings: Settings,
        timeout_s: float = 10.0,
        *,
        auth_get: AuthGet | None = None,
        public: HttpClient | None = None,
    ) -> None:
        self._settings = settings
        self._sid = settings.require("twilio_account_sid")
        self._auth = (self._sid, settings.require("twilio_auth_token"))
        self._from = settings.require("twilio_whatsapp_from")
        self._api = API.format(sid=self._sid)
        self._client = new_client(timeout_s)
        self._auth_get = auth_get or self._get_with_auth
        # Twilio's CDN hop is fetched as any stranger's link: no credentials, no internal address.
        self._public = public or PublicHttp(timeout_s=timeout_s, max_bytes=MAX_MEDIA_BYTES + 1)

    async def download_media(self, url: str) -> bytes:
        """Our credentials go only to Twilio's media URL; its redirect to the CDN gets none."""
        if not self._settings.is_twilio_media(url):
            raise TwilioError(None)
        got = await settle(self._auth_get(url, self._auth))
        if isinstance(got, Exception):
            raise TwilioError(None) from got
        status, location, body = got
        if status in REDIRECT_CODES and location:
            fetched = await settle(self._public.fetch_public(urljoin(url, location)))
            if isinstance(fetched, Exception):
                raise TwilioError(None) from fetched
            status, body = fetched.status, fetched.body
        if status >= 300:
            raise TwilioError(status)
        if len(body) > MAX_MEDIA_BYTES:
            raise ValueError(f"media over {MAX_MEDIA_BYTES} bytes")
        return body

    async def _get_with_auth(
        self, url: str, auth: tuple[str, str]
    ) -> tuple[int, str | None, bytes]:
        async with self._client.stream("GET", url, auth=auth) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_MEDIA_BYTES:
                    break
            return response.status_code, response.headers.get("location"), bytes(body)

    async def send_message(self, to: str, body: str) -> None:
        await self._call(
            "POST", "/Messages.json", data={"From": self._from, "To": to, "Body": body}
        )

    async def delete_message(self, message_sid: str) -> None:
        await self._call("DELETE", f"/Messages/{message_sid}.json")

    async def check_account(self) -> None:
        """Raises TwilioError unless Twilio accepts the account SID and token. Sends nothing."""
        await self._call("GET", ".json")

    async def _call(self, method: str, path: str, **kwargs: Any) -> None:
        sent = await settle(
            self._client.request(method, self._api + path, auth=self._auth, **kwargs)
        )
        if isinstance(sent, Exception):
            raise TwilioError(None) from sent
        if sent.status_code >= 400:
            raise TwilioError(sent.status_code)
