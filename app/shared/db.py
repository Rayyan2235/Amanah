import re
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import DictRow, dict_row

from app.shared.config import Settings, get_settings

SCHEMA_SQL = Path(__file__).with_name("schema.sql")

Connection = psycopg.AsyncConnection[DictRow]
# What a failed query or connection raises; callers outside this module catch it by this name.
DatabaseError = psycopg.Error
# A unique index refused a row: a duplicate rather than a fault.
UniqueViolation = psycopg.errors.UniqueViolation

# A result's public id: 96 random bits, so result and give links cannot be walked by number (E58).
_PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{16}")


def new_public_id() -> str:
    return secrets.token_urlsafe(12)


def is_public_id(text: str) -> bool:
    """True only for the shape new_public_id makes, so anything else is refused before a query."""
    return _PUBLIC_ID.fullmatch(text) is not None


LOCAL_DATABASE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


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


def is_local_database(conninfo: str, **params: Any) -> bool:
    """True only for a postgresql:// URL whose every host is on this machine (E51).

    The one rule for tests (tests/conftest.py) and the verify launcher: a URL that is unclear,
    names a service or has no host counts as not local.
    """
    hosts = database_hosts(conninfo, **params)
    return bool(hosts) and all(host in LOCAL_DATABASE_HOSTS for host in hosts or ())


async def connect(settings: Settings | None = None) -> Connection:
    """Open a connection whose rows come back as dicts. Use it as `async with await connect()`."""
    url = (settings or get_settings()).require("database_url")
    return await Connection.connect(url, row_factory=dict_row)


async def create_schema(conn: Connection) -> None:
    await conn.execute(SCHEMA_SQL.read_bytes())
