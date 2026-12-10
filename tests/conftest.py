import asyncio
import ipaddress
from collections.abc import Awaitable, Callable, Generator
from typing import Any, get_origin
from urllib.parse import parse_qs, urlsplit

import pytest

from app.shared import db

SKIP_IS_NOT_DONE = (
    "Skipped and xfail tests count as not done. Fix the code or the test; "
    "if the test is wrong, delete it and say why in the commit message."
)


LOCAL_DATABASE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
REMOTE_DATABASE_REFUSED = (
    "Tests may only open a database on this machine (E51). Set DATABASE_URL to a "
    "postgresql:// URL whose host is localhost, 127.0.0.1 or ::1. A test that writes or drops "
    "tables against the app's own database, such as Neon, would delete real data."
)


def database_hosts(conninfo: str, **params: Any) -> list[str] | None:
    """Every host and host address the connection could reach, or None if it is not clear."""
    url = urlsplit(conninfo)
    if url.scheme not in ("postgresql", "postgres"):
        return None
    query = parse_qs(url.query)
    if "service" in query or "service" in params:
        return None
    hosts: list[str] = []
    for host_port in url.netloc.rpartition("@")[2].split(","):
        host = host_port[1:].partition("]")[0] if host_port.startswith("[") else host_port
        hosts.append(host.partition(":")[0] if not host_port.startswith("[") else host)
    for key in ("host", "hostaddr"):
        for value in [*query.get(key, []), *([params[key]] if key in params else [])]:
            hosts.extend(str(value).split(","))
    return [host.lower() for host in hosts]


def refuse_remote_database(conninfo: str = "", **params: Any) -> None:
    """Fail the test unless every host in the connection is local (E51)."""
    hosts = database_hosts(conninfo, **params)
    if not hosts or any(host not in LOCAL_DATABASE_HOSTS for host in hosts):
        pytest.fail(REMOTE_DATABASE_REFUSED, pytrace=False)


def is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def refuse_remote_connection(connection: db.Connection) -> None:
    """Fail unless the live connection reached this machine (E51).

    The URL check cannot see PGHOST or PGHOSTADDR, which libpq reads from the environment, so
    this reads where the connection actually went before any statement runs.
    """
    host = connection.info.host
    address = connection.info.hostaddr
    local_host = host.lower() in LOCAL_DATABASE_HOSTS or host.startswith("/")
    if not local_host or (address and not is_loopback(address)):
        pytest.fail(f"{REMOTE_DATABASE_REFUSED} This connection reached {host} {address}.")


def guard(
    open_connection: Callable[..., Awaitable[db.Connection]],
) -> Callable[..., Awaitable[db.Connection]]:
    """Checks the URL before connecting and the live connection after, closing it if remote."""

    async def connect(conninfo: str = "", **params: Any) -> db.Connection:
        refuse_remote_database(conninfo, **params)
        connection = await open_connection(conninfo, **params)
        try:
            refuse_remote_connection(connection)
        except BaseException:
            await connection.close()
            raise
        return connection

    return connect


@pytest.fixture(autouse=True, scope="session")
def local_database_only() -> Generator[Callable[..., None]]:
    """Guards the connection class app.shared.db opens, the only way into the database."""
    connection_class = get_origin(db.Connection)
    assert connection_class is not None, "app.shared.db.Connection is no longer a psycopg class"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(connection_class, "connect", guard(connection_class.connect))
        yield refuse_remote_database


@pytest.fixture
def guarded_connect() -> Callable[
    [Callable[..., Awaitable[db.Connection]]], Callable[..., Awaitable[db.Connection]]
]:
    return guard


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.skipped:
        report.outcome = "failed"
        report.longrepr = SKIP_IS_NOT_DONE
    return report


@pytest.fixture
def anyio_backend() -> tuple[str, dict[str, object]]:
    """psycopg's async mode cannot use the Windows default event loop."""
    return "asyncio", {"loop_factory": asyncio.SelectorEventLoop}
