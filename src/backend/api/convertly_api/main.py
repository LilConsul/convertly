"""HTTP API for convertly."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from convertly_api.routers import api_router
from convertly_core import __version__
from convertly_core.settings import settings

# Routes get their /api prefix from api_router. The docs URLs belong to the app, not a router,
# so they spell the prefix out.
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
app.include_router(api_router)


def run() -> None:
    """Serve the API with uvicorn on port 8000."""
    import uvicorn

    uvicorn.run(
        "convertly_api.main:app",
        host="0.0.0.0",  # noqa: S104 - must listen on all interfaces inside the container
        port=8000,
        log_level=settings.log_level.lower(),
        reload=settings.api_reload,
        # Behind nginx: take client IP and scheme from X-Forwarded-* sent by trusted proxies.
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
    )
