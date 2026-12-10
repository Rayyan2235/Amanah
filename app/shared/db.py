from pathlib import Path

import psycopg
from psycopg.rows import DictRow, dict_row

from app.shared.config import Settings, get_settings

SCHEMA_SQL = Path(__file__).with_name("schema.sql")

Connection = psycopg.AsyncConnection[DictRow]
# What a failed query or connection raises; callers outside this module catch it by this name.
DatabaseError = psycopg.Error


async def connect(settings: Settings | None = None) -> Connection:
    """Open a connection whose rows come back as dicts. Use it as `async with await connect()`."""
    url = (settings or get_settings()).require("database_url")
    return await Connection.connect(url, row_factory=dict_row)


async def create_schema(conn: Connection) -> None:
    await conn.execute(SCHEMA_SQL.read_bytes())
