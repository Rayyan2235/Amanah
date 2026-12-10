"""Twilio's REST API for the WhatsApp worker: media download, send and delete (section 6.4).

The twilio package is only for the webhook's signature check, so these are plain HTTP calls.
"""

from typing import Any, Protocol

from app.pipeline import settle
from app.shared.config import Settings
from app.shared.http import new_client

API = "https://api.twilio.com/2010-04-01/Accounts/{sid}"
MAX_MEDIA_BYTES = 8_000_000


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
    def __init__(self, settings: Settings, timeout_s: float = 10.0) -> None:
        self._sid = settings.require("twilio_account_sid")
        self._auth = (self._sid, settings.require("twilio_auth_token"))
        self._from = settings.require("twilio_whatsapp_from")
        self._api = API.format(sid=self._sid)
        self._client = new_client(timeout_s)

    async def download_media(self, url: str) -> bytes:
        """Twilio needs auth on media; httpx drops the header if a redirect leaves the host."""

        async def read() -> bytes:
            async with self._client.stream(
                "GET", url, auth=self._auth, follow_redirects=True
            ) as response:
                if response.status_code >= 400:
                    raise TwilioError(response.status_code)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_MEDIA_BYTES:
                        raise ValueError(f"media over {MAX_MEDIA_BYTES} bytes")
                return bytes(body)

        got = await settle(read())
        if isinstance(got, TwilioError | ValueError):
            raise got
        if isinstance(got, Exception):
            raise TwilioError(None) from got
        return got

    async def send_message(self, to: str, body: str) -> None:
        await self._call(
            "POST", "/Messages.json", data={"From": self._from, "To": to, "Body": body}
        )

    async def delete_message(self, message_sid: str) -> None:
        await self._call("DELETE", f"/Messages/{message_sid}.json")

    async def _call(self, method: str, path: str, **kwargs: Any) -> None:
        sent = await settle(
            self._client.request(method, self._api + path, auth=self._auth, **kwargs)
        )
        if isinstance(sent, Exception):
            raise TwilioError(None) from sent
        if sent.status_code >= 400:
            raise TwilioError(sent.status_code)
