import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.give import routes as give_routes
from app.intake import web, whatsapp
from app.jobs import worker
from app.pipeline import build_deps
from app.registry import vetter
from app.registry.loader import Registry, load_registry
from app.shared.config import get_settings
from app.shared.web import STATIC_DIR
from app.stats import routes as stats_routes


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Approved vetter entries join the files, so a restart keeps every approval (T5.1).
    app.state.registry = Registry([*load_registry(), *await vetter.boot_entries(settings)])
    # The one PipelineDeps: the web page and the WhatsApp worker share it, so the indexes load once.
    app.state.deps = await asyncio.to_thread(build_deps, settings, app.state.registry)
    app.state.pipeline = web.LivePipeline(app.state.deps)
    tasks, app.state.wake_worker = await worker.start(settings, app.state.deps)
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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
