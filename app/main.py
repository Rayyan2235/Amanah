from fastapi import FastAPI

app = FastAPI(title="Amanah")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
