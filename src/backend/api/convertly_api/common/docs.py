"""``/api/docs``: FastAPI's Swagger UI, with the CSRF header its requests need.

A write that authenticates by the session cookie must carry ``X-Requested-With``
(`common.middleware.csrf`). Swagger UI sends no such header, so "Try it out" on a ``POST``/``DELETE``
would get ``403 csrf_header_missing``; this page adds it to every request. The header is not
auth, so it is no security scheme. ``/api/redoc`` and ``/api/openapi.json`` stay FastAPI's own.
"""

from typing import TYPE_CHECKING, Final

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse

from convertly_api.common.middleware.csrf import CSRF_HEADER
from convertly_api.common.urls import DOCS_URL

if TYPE_CHECKING:
    from fastapi import FastAPI

# Swagger UI's config takes JSON values, but an interceptor is a function: it goes in before
# the `presets`, which FastAPI's page always writes.
_PRESETS: Final = "presets: ["
REQUEST_INTERCEPTOR: Final = (
    f'requestInterceptor: (request) => {{ request.headers["{CSRF_HEADER}"] = "swagger-ui"; '
    "return request; },\n    "
)


def swagger_ui_html(*, openapi_url: str, title: str) -> str:
    """FastAPI's Swagger UI page, with `REQUEST_INTERCEPTOR` added to its config."""
    page = bytes(get_swagger_ui_html(openapi_url=openapi_url, title=title).body).decode()
    if page.count(_PRESETS) != 1:
        raise RuntimeError("FastAPI's Swagger UI page changed: cannot add the CSRF header")
    return page.replace(_PRESETS, REQUEST_INTERCEPTOR + _PRESETS)


def install(app: FastAPI) -> None:
    """Serve `swagger_ui_html` at `DOCS_URL`; the app must be built with ``docs_url=None``."""
    page = swagger_ui_html(openapi_url=app.openapi_url or "", title=f"{app.title} - Swagger UI")

    @app.get(DOCS_URL, include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        return HTMLResponse(page)
