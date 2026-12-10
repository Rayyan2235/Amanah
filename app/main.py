from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.intake import web
from app.registry.loader import load_registry
from app.shared.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.registry = load_registry()
    yield


# FastAPI's docs pages load scripts from a CDN, so they are off unless AMANAH_DEV_DOCS is set.
docs = get_settings().amanah_dev_docs
app = FastAPI(
    title="Amanah",
    lifespan=lifespan,
    docs_url="/docs" if docs else None,
    redoc_url="/redoc" if docs else None,
    openapi_url="/openapi.json" if docs else None,
)
app.mount("/static", StaticFiles(directory=web.STATIC_DIR), name="static")
app.include_router(web.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
