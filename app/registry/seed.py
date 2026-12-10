"""Load app/registry/data/*.json into Postgres: `python -m app.registry.seed`."""

import asyncio
import json

from app.registry.loader import Registry, load_registry
from app.shared.db import Connection, connect, create_schema
from app.shared.logging import get_logger

log = get_logger("registry.seed")


async def seed(conn: Connection, registry: Registry) -> None:
    """Replace the stored registry with the files, so removed entries disappear too."""
    async with conn.transaction():
        await conn.execute("delete from registry_entry")
        for entry in registry:
            await conn.execute(
                "insert into registry_entry (id, name, cause, story_text, official_url, payees,"
                " verified_by, verified_source_url, sample)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    entry.id,
                    entry.name,
                    entry.cause,
                    entry.story_text,
                    str(entry.official_url),
                    list(entry.payees),
                    entry.verified_by,
                    str(entry.verified_source_url),
                    entry.sample,
                ),
            )
            for image in entry.images:
                await conn.execute(
                    "insert into registry_image (entry_id, source_url, path, phashes)"
                    " values (%s, %s, %s, %s::jsonb)",
                    (
                        entry.id,
                        str(image.source_url) if image.source_url else None,
                        image.path,
                        json.dumps(image.phashes),
                    ),
                )


async def main() -> None:
    registry = load_registry()
    async with await connect() as conn:
        await create_schema(conn)
        await seed(conn, registry)
    log.info("seeded %d registry entries", len(registry))


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
