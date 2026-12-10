import re
import secrets
from pathlib import Path

import psycopg
from psycopg.rows import DictRow, dict_row

from app.shared.config import Settings, get_settings

SCHEMA_SQL = Path(__file__).with_name("schema.sql")

Connection = psycopg.AsyncConnection[DictRow]
# What a failed query or connection raises; callers outside this module catch it by this name.
DatabaseError = psycopg.Error

# A result's public id: 96 random bits, so result and give links cannot be walked by number (E58).
_PUBLIC_ID = re.compile(r"[A-Za-z0-9_-]{16}")


def new_public_id() -> str:
    return secrets.token_urlsafe(12)


def is_public_id(text: str) -> bool:
    """True only for the shape new_public_id makes, so anything else is refused before a query."""
    return _PUBLIC_ID.fullmatch(text) is not None


async def connect(settings: Settings | None = None) -> Connection:
    """Open a connection whose rows come back as dicts. Use it as `async with await connect()`."""
    url = (settings or get_settings()).require("database_url")
    return await Connection.connect(url, row_factory=dict_row)


async def create_schema(conn: Connection) -> None:
    await conn.execute(SCHEMA_SQL.read_bytes())
