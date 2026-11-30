from fastapi import FastAPI

from convertly_core import __version__, registry

app = FastAPI(title="Convertly API", version=__version__)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/formats")
def formats() -> list[dict[str, str]]:
    return [{"source": s, "target": t} for s, t in registry.supported()]


def run() -> None:
    import uvicorn

    uvicorn.run("convertly_api.main:app", host="0.0.0.0", port=8000)  # noqa: S104 - must listen on all interfaces inside the container
