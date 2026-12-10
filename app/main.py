import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.give import routes as give_routes
from app.intake import whatsapp
from app.jobs import worker
from app.shared.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    tasks, app.state.wake_worker = await worker.start(get_settings())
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
