"""E51: no test may open a database that is not on this machine. Nothing here connects."""

from collections.abc import Callable

import pytest
from pydantic import SecretStr

from app.shared.config import Settings
from app.shared.db import connect

NEON = "postgresql://app:secret@ep-quiet-sky-123456.eu-central-1.aws.neon.example/neondb"

pytestmark = pytest.mark.anyio


async def test_the_app_connect_refuses_a_neon_host() -> None:
    with pytest.raises(pytest.fail.Exception, match="E51"):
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
    with pytest.raises(pytest.fail.Exception, match="E51"):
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
