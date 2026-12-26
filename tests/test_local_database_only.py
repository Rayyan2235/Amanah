"""No test may open a database that is not on this machine. Nothing here connects."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import SecretStr

from app.shared.config import Settings
from app.shared.db import Connection, connect

NEON = "postgresql://app:secret@ep-quiet-sky-123456.eu-central-1.aws.neon.example/neondb"

pytestmark = pytest.mark.anyio


async def test_the_app_connect_refuses_a_neon_host() -> None:
    with pytest.raises(pytest.fail.Exception, match="only open a database on this machine"):
        await connect(Settings(database_url=SecretStr(NEON)))


@pytest.mark.parametrize(
    ("conninfo", "params"),
    [
        (NEON, {}),
        ("postgresql://localhost/x", {"host": "ep-quiet-sky-123456.aws.neon.example"}),
        ("postgresql://localhost,ep-quiet-sky-123456.aws.neon.example/x", {}),
        ("postgresql://localhost/x?hostaddr=203.0.113.7", {}),
        ("postgresql://localhost/x?host=ep-quiet-sky-123456.aws.neon.example", {}),
        ("postgresql://localhost/x?service=prod", {}),
        ("postgresql:///x", {}),
        ("host=localhost dbname=x", {}),
        ("postgresql://localhost.ep-quiet-sky-123456.aws.neon.example/x", {}),
    ],
)
def test_any_host_that_is_not_local_is_refused(
    local_database_only: Callable[..., None], conninfo: str, params: dict[str, str]
) -> None:
    with pytest.raises(pytest.fail.Exception, match="only open a database on this machine"):
        local_database_only(conninfo, **params)


@pytest.mark.parametrize(
    "conninfo",
    [
        "postgresql://postgres@localhost:5432/postgres",
        "postgresql://127.0.0.1/postgres",
        "postgresql://postgres@[::1]:5432/postgres",
        "postgresql://u:p@LOCALHOST:5432,127.0.0.1:5433/x?hostaddr=127.0.0.1",
    ],
)
def test_a_local_host_is_allowed(local_database_only: Callable[..., None], conninfo: str) -> None:
    local_database_only(conninfo)


Guard = Callable[[Callable[..., Awaitable[Connection]]], Callable[..., Awaitable[Connection]]]


@dataclass
class FakeConnection:
    """Where a connection went, as libpq reports it after PGHOST and PGHOSTADDR apply."""

    info: SimpleNamespace
    closed: bool = False

    async def close(self) -> None:
        self.closed = True


def reached(host: str, hostaddr: str) -> FakeConnection:
    return FakeConnection(SimpleNamespace(host=host, hostaddr=hostaddr))


def opens(fake: FakeConnection) -> Callable[..., Awaitable[Connection]]:
    async def open_connection(conninfo: str = "", **params: Any) -> Connection:
        return cast(Connection, fake)

    return open_connection


@pytest.mark.parametrize(
    ("host", "hostaddr"),
    [
        ("localhost", "203.0.113.7"),
        ("ep-quiet-sky-123456.aws.neon.example", ""),
        ("ep-quiet-sky-123456.aws.neon.example", "127.0.0.1"),
        ("localhost", "not-an-address"),
    ],
)
async def test_a_live_connection_that_reached_a_remote_host_is_refused_and_closed(
    guarded_connect: Guard, host: str, hostaddr: str
) -> None:
    fake = reached(host, hostaddr)
    with pytest.raises(pytest.fail.Exception, match="only open a database on this machine"):
        await guarded_connect(opens(fake))("postgresql://localhost/x")
    assert fake.closed


@pytest.mark.parametrize(
    ("host", "hostaddr"),
    [
        ("localhost", "127.0.0.1"),
        ("localhost", "::1"),
        ("127.0.0.1", "127.0.0.1"),
        ("::1", ""),
        ("/var/run/postgresql", ""),
    ],
)
async def test_a_live_connection_on_this_machine_is_kept(
    guarded_connect: Guard, host: str, hostaddr: str
) -> None:
    fake = reached(host, hostaddr)
    connection = await guarded_connect(opens(fake))("postgresql://localhost/x")
    assert connection is cast(Connection, fake)
    assert not fake.closed
