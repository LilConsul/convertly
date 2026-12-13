"""The API's own paths, outside the versioned routes.

They are code, not settings: nginx and the Vite dev proxy pass only `API_ROOT` to the API, and
the paths end up in the committed ``docs/openapi.json``. This module imports nothing from the
app, so every other module can use it.
"""

from typing import Final

API_ROOT: Final = "/api"
OPENAPI_URL: Final = f"{API_ROOT}/openapi.json"
DOCS_URL: Final = f"{API_ROOT}/docs"
REDOC_URL: Final = f"{API_ROOT}/redoc"
API_V1: Final = f"{API_ROOT}/v1"
"""The prefix of every versioned route; `router.api_router` carries it."""
