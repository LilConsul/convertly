from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from convertly_core import __version__, registry
from convertly_core.settings import settings

# Every route lives under /api, so the reverse proxy and the Vite dev proxy pass paths through
# unchanged. The docs follow, at /api/docs.
app = FastAPI(
    title="Convertly API",
    version=__version__,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)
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
        # Behind nginx: take client IP and scheme from X-Forwarded-* sent by trusted proxies.
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
    )
