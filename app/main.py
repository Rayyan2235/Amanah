import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.give import routes as give_routes
from app.intake import whatsapp
from app.jobs import worker
from app.pipeline import build_deps
from app.registry.loader import load_registry
from app.shared.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # The one PipelineDeps: the web page and the WhatsApp worker share it, so the indexes load once.
    app.state.deps = await asyncio.to_thread(build_deps, settings, load_registry())
    tasks, app.state.wake_worker = await worker.start(settings, app.state.deps)
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Amanah", lifespan=lifespan)
app.include_router(give_routes.router)
app.include_router(whatsapp.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
