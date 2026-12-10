import asyncio
import ipaddress
from collections.abc import Callable

import httpx2
import pytest

from app.shared import http as http_module
from app.shared.http import (
    BlockedAddress,
    FetchError,
    HttpClient,
    IPAddress,
    PublicHttp,
    new_client,
)

pytestmark = pytest.mark.anyio

PUBLIC_IP = "93.184.216.34"
Handler = Callable[[httpx2.Request], httpx2.Response]


def make_http(handler: Handler, dns: dict[str, list[str]], max_bytes: int = 256_000) -> HttpClient:
    async def resolve(host: str, port: int) -> list[IPAddress]:
        return [ipaddress.ip_address(ip) for ip in dns[host]]

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return PublicHttp(client=client, resolve=resolve, max_bytes=max_bytes)


def never_called(request: httpx2.Request) -> httpx2.Response:
    raise AssertionError(f"no request should be sent, got {request.url}")


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b::a00:1",
        "::7f00:1",
        "fec0::1",
        "2002:7f00:1::",
    ],
)
async def test_refuses_hosts_that_resolve_to_internal_addresses(ip: str) -> None:
    http = make_http(never_called, {"inside.example": [ip]})

    with pytest.raises(BlockedAddress):
        await http.fetch_public("https://inside.example/")


async def test_refuses_when_any_resolved_address_is_internal() -> None:
    http = make_http(never_called, {"mixed.example": [PUBLIC_IP, "10.0.0.1"]})

    with pytest.raises(BlockedAddress):
        await http.fetch_public("https://mixed.example/")


@pytest.mark.parametrize(
    "url",
    [
        "https://site.example:8443/",
        "http://site.example:22/",
        "ftp://site.example/",
        "file:///etc/passwd",
    ],
)
async def test_refuses_other_ports_and_schemes(url: str) -> None:
    http = make_http(never_called, {"site.example": [PUBLIC_IP]})

    with pytest.raises(BlockedAddress):
        await http.fetch_public(url)


async def test_connects_to_the_checked_address_with_the_original_host_name() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, text="ok")

    http = make_http(handler, {"site.example": [PUBLIC_IP]})

    result = await http.fetch_public("https://site.example/f/help?x=1")

    assert str(seen[0].url) == f"https://{PUBLIC_IP}/f/help?x=1"
    assert seen[0].headers["host"] == "site.example"
    assert seen[0].extensions["sni_hostname"] == "site.example"
    assert (result.status, result.url, result.body) == (
        200,
        "https://site.example/f/help?x=1",
        b"ok",
    )


async def test_follows_redirects_by_hand_and_lists_every_hop() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.headers["host"] == "bit.example":
            return httpx2.Response(301, headers={"location": "https://site.example/a"})
        if request.url.path == "/a":
            return httpx2.Response(302, headers={"location": "/b"})
        return httpx2.Response(200, text="done")

    http = make_http(handler, {"bit.example": [PUBLIC_IP], "site.example": [PUBLIC_IP]})

    result = await http.fetch_public("https://bit.example/3abc")

    assert result.hops == (
        "https://bit.example/3abc",
        "https://site.example/a",
        "https://site.example/b",
    )
    assert (result.status, result.url) == (200, "https://site.example/b")


async def test_refuses_a_redirect_to_an_internal_address() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"location": "http://metadata.example/latest"})

    http = make_http(
        handler, {"site.example": [PUBLIC_IP], "metadata.example": ["169.254.169.254"]}
    )

    with pytest.raises(BlockedAddress):
        await http.fetch_public("https://site.example/")


@pytest.mark.parametrize("url", ["http://[::1", "https://‥.example/"])
async def test_a_malformed_url_becomes_fetch_error(url: str) -> None:
    http = make_http(never_called, {})

    with pytest.raises(FetchError):
        await http.fetch_public(url)


async def test_a_malformed_redirect_becomes_fetch_error() -> None:
    http = make_http(
        lambda _: httpx2.Response(302, headers={"location": "http://[::1"}),
        {"site.example": [PUBLIC_IP]},
    )

    with pytest.raises(FetchError):
        await http.fetch_public("https://site.example/")


async def test_two_hosts_on_one_address_never_share_a_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reused connection would skip the second host's certificate check (E38)."""
    writers: list[asyncio.StreamWriter] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers.append(writer)
        while await reader.read(4096):
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(http_module, "ALLOWED_PORTS", (port,))
    monkeypatch.setattr(http_module, "is_public", lambda ip: True)

    async def resolve(host: str, port: int) -> list[IPAddress]:
        return [ipaddress.ip_address("127.0.0.1")]

    http = PublicHttp(resolve=resolve)
    try:
        async with asyncio.timeout(5):
            await http.fetch_public(f"http://one.example:{port}/")
            await http.fetch_public(f"http://two.example:{port}/")
    finally:
        for writer in writers:
            writer.close()
        server.close()

    assert len(writers) == 2


async def test_gives_up_after_five_redirects() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"location": f"{request.url.path}x"})

    http = make_http(handler, {"loop.example": [PUBLIC_IP]})

    with pytest.raises(FetchError, match="redirects"):
        await http.fetch_public("https://loop.example/")


async def test_reads_at_most_max_bytes() -> None:
    http = make_http(
        lambda _: httpx2.Response(200, content=b"a" * 50), {"big.example": [PUBLIC_IP]}, 10
    )

    result = await http.fetch_public("https://big.example/")

    assert result.body == b"a" * 10


async def test_an_error_status_is_a_result_not_an_exception() -> None:
    http = make_http(lambda _: httpx2.Response(403), {"wall.example": [PUBLIC_IP]})

    result = await http.fetch_public("https://wall.example/")

    assert result.status == 403


async def test_a_network_failure_becomes_fetch_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    http = make_http(handler, {"slow.example": [PUBLIC_IP]})

    with pytest.raises(FetchError):
        await http.fetch_public("https://slow.example/")


async def test_unresolvable_host_becomes_fetch_error() -> None:
    async def resolve(host: str, port: int) -> list[IPAddress]:
        raise OSError("no such host")

    http = PublicHttp(
        client=httpx2.AsyncClient(transport=httpx2.MockTransport(never_called)), resolve=resolve
    )

    with pytest.raises(FetchError):
        await http.fetch_public("https://nowhere.example/")


def test_new_client_always_has_a_timeout() -> None:
    assert new_client(timeout_s=4.0).timeout == httpx2.Timeout(4.0)
