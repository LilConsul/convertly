"""HTTP API for convertly."""

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from convertly_api.common import docs, handlers, logfilter, openapi
from convertly_api.common.middleware.csrf import CsrfMiddleware
from convertly_api.common.middleware.rate_limit import RateLimitMiddleware
from convertly_api.common.middleware.request_id import RequestIdMiddleware
from convertly_api.common.middleware.uri_length import UriLengthMiddleware
from convertly_api.common.urls import OPENAPI_URL, REDOC_URL
from convertly_api.events.reader import StreamReader
from convertly_api.metrics.router import router as metrics_router
from convertly_api.router import api_router
from convertly_core import __version__
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.loader import load_at_startup
from convertly_core.infra.logs import Service, configure_logging
from convertly_core.settings import Settings, settings

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

logger = logging.getLogger(__name__)


def warn_about_insecure_settings(config: Settings) -> None:
    """Log what must not reach production: the public development session secret."""
    if config.uses_dev_session_secret:
        logger.warning(
            "SESSION_SECRET is not set: sessions are signed with the public development "
            "default. Set SESSION_SECRET in production."
        )


def redis_client(config: Settings) -> Redis:
    """A Redis client whose calls give up after `redis_timeout_seconds`."""
    return Redis.from_url(
        config.redis_url,
        decode_responses=True,
        socket_timeout=config.redis_timeout_seconds,
        socket_connect_timeout=config.redis_timeout_seconds,
    )


def reader_client(config: Settings) -> Redis:
    """The stream reader's own client: its socket timeout stays above the reader's 1 s `XREAD BLOCK`."""
    return Redis.from_url(
        config.redis_url,
        decode_responses=True,
        socket_timeout=config.redis_timeout_seconds + 2,
        socket_connect_timeout=config.redis_timeout_seconds,
    )


async def _stop(task: asyncio.Task[None]) -> None:
    """Cancel `task` and wait for it; a cancellation of the caller itself still propagates."""
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Create the Redis clients, start the stream reader; stop them on shutdown."""
    warn_about_insecure_settings(settings)
    # Undone in reverse order on shutdown, each step even if an earlier one raised.
    async with AsyncExitStack() as stack:
        app.state.redis = await stack.enter_async_context(redis_client(settings))
        await load_at_startup(app.state.redis, LIBRARY)
        reader_redis = await stack.enter_async_context(reader_client(settings))
        app.state.reader = StreamReader(reader_redis)
        reading = asyncio.create_task(app.state.reader.run(), name="stream-reader")
        stack.push_async_callback(_stop, reading)
        yield


def create_app() -> FastAPI:
    """The API app: routes under /api/v1, docs under /api, one error body for all errors."""
    # The docs URLs belong to the app, not a router, so they spell the prefix out.
    application = FastAPI(
        title="Convertly API",
        version=__version__,
        docs_url=None,  # served by `common.docs`, which adds the CSRF header
        redoc_url=REDOC_URL,
        openapi_url=OPENAPI_URL,
        lifespan=lifespan,
        generate_unique_id_function=lambda route: route.name,
    )
    logfilter.install()  # share tokens never reach the access log
    handlers.install(application)
    application.add_middleware(RateLimitMiddleware)  # inside the CSRF guard: its 403 is not counted
    application.add_middleware(CsrfMiddleware)
    application.add_middleware(UriLengthMiddleware)  # inside CORS: its 414 carries CORS headers
    application.add_middleware(  # outside the CSRF guard, so its 403 carries the CORS headers
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "Location",
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )
    application.add_middleware(RequestIdMiddleware)  # added last: runs first
    application.include_router(api_router)
    # Outside /api: not part of the contract, and nginx routes only /api/ to the API.
    application.include_router(metrics_router)
    # Read by hand, so referred to by `$ref` rather than by an annotation.
    openapi.install(application)
    docs.install(application)
    return application


app = create_app()


def run() -> None:
    """Serve the API with uvicorn on port 8000."""
    import uvicorn

    configure_logging(settings.log_level, fmt=settings.log_format, service=Service.API)
    uvicorn.run(
        "convertly_api.main:app",
        host="0.0.0.0",  # noqa: S104 - must listen on all interfaces inside the container
        port=8000,
        log_level=settings.log_level.lower(),
        # Keep the root logger configured above: uvicorn's loggers propagate to it, so its
        # access and error lines share the format (and the request id).
        log_config=None,
        reload=settings.api_reload,
        # Behind nginx: take client IP and scheme from X-Forwarded-* sent by trusted proxies.
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
    )
