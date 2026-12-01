"""The HTTP app."""

from fastapi import FastAPI

app = FastAPI(title="${name}")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}
