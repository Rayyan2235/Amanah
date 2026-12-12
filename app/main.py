import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.give import routes as give_routes
from app.intake import web, whatsapp
from app.jobs import worker
from app.pipeline import LiveDeps, build_deps, settle
from app.registry import vetter
from app.registry.loader import Registry, load_registry
from app.shared.config import Settings, get_settings
from app.shared.db import connect, create_schema
from app.shared.logging import get_logger
from app.shared.web import STATIC_DIR
from app.stats import routes as stats_routes

_LOG = get_logger("main")
# Long enough for a hosted database that was asleep.
TABLES_TIMEOUT_S = 15.0


async def _create_tables(settings: Settings) -> None:
    async with await connect(settings) as conn:
        await create_schema(conn)


async def _prepare_database(settings: Settings) -> None:
    """Make the tables in a new database, so adding DATABASE_URL is the whole set up.

    The app starts without its database: checks still run, and nothing is saved.
    """
    if not settings.database_url.get_secret_value():
        return
    outcome = await settle(_create_tables(settings), TABLES_TIMEOUT_S)
    if isinstance(outcome, Exception):
        _LOG.error("database not ready after %s, so nothing is saved", type(outcome).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    await _prepare_database(settings)
    # Approved vetter entries join the files, so a restart keeps every approval (T5.1).
    registry = Registry([*load_registry(), *await vetter.boot_entries(settings)])
    # The one PipelineDeps: the web page and the WhatsApp worker share it, so the indexes load
    # once. Both read live.current on each call, so swapping it reaches every check.
    deps = await asyncio.to_thread(build_deps, settings, registry)
    app.state.live = LiveDeps(deps, partial(build_deps, settings))
    app.state.pipeline = web.LivePipeline(app.state.live)
    tasks, app.state.wake_worker = await worker.start(settings, app.state.live)
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


# FastAPI's docs pages load scripts from a CDN, so they are off unless AMANAH_DEV_DOCS is set.
docs = get_settings().amanah_dev_docs
app = FastAPI(
    title="Amanah",
    lifespan=lifespan,
    docs_url="/docs" if docs else None,
    redoc_url="/redoc" if docs else None,
    openapi_url="/openapi.json" if docs else None,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(web.router)
app.include_router(give_routes.router)
app.include_router(stats_routes.router)
app.include_router(whatsapp.router)


async def _rebuild_registry() -> None:
    async with await connect() as conn:
        approved = await vetter.approved_entries(conn)
    live: LiveDeps = app.state.live
    await live.swap(Registry([*load_registry(), *approved]))


async def reload_registry() -> bool:
    """The vetter console's reload (T5.1): the files plus approved rows, with no restart.

    Unlike the boot, a database it cannot reach is a failure here, never a quiet swap to the
    files only, which would drop every approval from the running checks.
    """
    outcome = await settle(_rebuild_registry())
    if isinstance(outcome, Exception):
        _LOG.error("registry not reloaded after %s", type(outcome).__name__)
        return False
    return True


async def story_owner(text: str) -> str | None:
    live: LiveDeps = app.state.live
    return await live.story_owner(text)


app.include_router(vetter.build_router(reload_registry, story_owner=story_owner))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
