from fastapi import FastAPI

from app.give import routes as give_routes

app = FastAPI(title="Amanah")
app.include_router(give_routes.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
