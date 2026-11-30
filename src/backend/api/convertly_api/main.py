from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from convertly_core import __version__, registry
from convertly_core.settings import settings

app = FastAPI(title="Convertly API", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/formats")
def formats() -> list[dict[str, str]]:
    return [{"source": s, "target": t} for s, t in registry.supported()]


@app.get("/api/limits")
def limits() -> dict[str, int]:
    return {
        "max_upload_size": settings.max_upload_size,
        "file_ttl_seconds": settings.file_ttl_seconds,
    }


def run() -> None:
    import uvicorn

    uvicorn.run(
        "convertly_api.main:app",
        host="0.0.0.0",  # noqa: S104 - must listen on all interfaces inside the container
        port=8000,
        log_level=settings.log_level.lower(),
    )
