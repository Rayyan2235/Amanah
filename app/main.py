from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.intake import web
from app.registry.loader import load_registry


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.registry = load_registry()
    yield


app = FastAPI(title="Amanah", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=web.STATIC_DIR), name="static")
app.include_router(web.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
