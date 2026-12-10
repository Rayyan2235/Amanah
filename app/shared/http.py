import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

import httpx2

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[IPAddress]]]

DEFAULT_PORTS = {"http": 80, "https": 443}
ALLOWED_PORTS = (80, 443)
NAT64 = ipaddress.ip_network("64:ff9b::/96")
IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
SIIT = ipaddress.ip_network("::ffff:0:0:0/96")
REDIRECT_CODES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
USER_AGENT = "Amanah/0.1 (donation appeal checker)"


class FetchError(Exception):
    """The page could not be fetched: network error, timeout or too many redirects."""


class BlockedAddress(FetchError):
    """The URL points at an address or port we never fetch from (E21)."""


@dataclass(frozen=True)
class FetchResult:
    status: int
    url: str
    hops: tuple[str, ...]
    body: bytes


class HttpClient(Protocol):
    """What checks depend on. PublicHttp is the real one; tests and the eval pass stubs."""

    async def fetch_public(self, url: str) -> FetchResult: ...


def new_client(
    timeout_s: float = 5.0,
    keepalive: bool = True,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> httpx2.AsyncClient:
    """The one way to make an HTTP client: always with a timeout and one connect retry.

    Tests pass a transport (an httpx2.MockTransport) in place of the network.
    """
    limits = httpx2.Limits() if keepalive else httpx2.Limits(max_keepalive_connections=0)
    return httpx2.AsyncClient(
        timeout=httpx2.Timeout(timeout_s),
        headers={"user-agent": USER_AGENT},
        transport=transport or httpx2.AsyncHTTPTransport(retries=1, trust_env=False, limits=limits),
        trust_env=False,
    )


async def resolve_host(host: str, port: int) -> list[IPAddress]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [ipaddress.ip_address(info[4][0]) for info in infos]


def is_public(ip: IPAddress) -> bool:
    """IPv6 forms that carry an IPv4 address are judged by that IPv4 address."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in IPV4_COMPATIBLE or ip in SIIT or ip.is_site_local:
            return False
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


class PublicHttp:
    """Fetches links from strangers without letting them reach our own network (E21).

    Each hop is resolved, every address checked, and the request sent to the checked address,
    so a second DNS answer cannot swap in an internal one.
    """

    def __init__(
        self,
        transport: httpx2.AsyncBaseTransport | None = None,
        resolve: Resolver = resolve_host,
        timeout_s: float = 3.0,
        max_bytes: int = 256_000,
    ) -> None:
        # Connections are keyed by the pinned IP, so a reused one would skip a host's TLS check.
        self._client = new_client(timeout_s, keepalive=False, transport=transport)
        self._resolve = resolve
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes

    async def fetch_public(self, url: str) -> FetchResult:
        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._follow(url)
        except (TimeoutError, httpx2.HTTPError, httpx2.InvalidURL, ValueError, OSError) as error:
            raise FetchError(f"could not fetch {url}: {error!r}") from error

    async def _follow(self, url: str) -> FetchResult:
        hops = [url]
        while True:
            status, location, body = await self._get_once(httpx2.URL(hops[-1]))
            if status not in REDIRECT_CODES or location is None:
                return FetchResult(status=status, url=hops[-1], hops=tuple(hops), body=body)
            if len(hops) > MAX_REDIRECTS:
                raise FetchError(f"more than {MAX_REDIRECTS} redirects from {url}")
            hops.append(str(httpx2.URL(hops[-1]).join(location)))

    async def _get_once(self, url: httpx2.URL) -> tuple[int, str | None, bytes]:
        ip = await self._checked_address(url)
        pinned = url.copy_with(host=str(ip))
        request = self._client.build_request(
            "GET",
            pinned,
            headers={"host": url.netloc.decode("ascii")},
            extensions={"sni_hostname": url.host},
        )
        response = await self._client.send(request, stream=True)
        try:
            body = await self._read_capped(response)
        finally:
            await response.aclose()
        return response.status_code, response.headers.get("location"), body

    async def _checked_address(self, url: httpx2.URL) -> IPAddress:
        default_port = DEFAULT_PORTS.get(url.scheme)
        if default_port is None or not url.host:
            raise BlockedAddress(f"only http and https links are fetched, not {url}")
        port = url.port or default_port
        if port not in ALLOWED_PORTS:
            raise BlockedAddress(f"only ports 80 and 443 are fetched, not {port}")
        addresses = await self._resolve(url.host, port)
        if not addresses or not all(is_public(ip) for ip in addresses):
            raise BlockedAddress(f"{url.host} resolves to an address we never fetch from")
        return addresses[0]

    async def _read_capped(self, response: httpx2.Response) -> bytes:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk[: self._max_bytes - len(body)])
            if len(body) >= self._max_bytes:
                break
        return bytes(body)
