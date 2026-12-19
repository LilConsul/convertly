"""A limit on how long a request URI may be."""

from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import UriTooLongHttpError, error_response

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

# Path and query string together, as sent. nginx refuses a request line over its 8 KiB buffer
# first; this is the API's own limit, below it.
MAX_URI_BYTES: Final = 8000


class UriLengthMiddleware:
    """Pure ASGI middleware, before routing and before the body is read.

    A URI over `MAX_URI_BYTES` is ``414`` with the standard error body.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raw_path = scope.get("raw_path") or scope["path"].encode()
            query = scope.get("query_string", b"")
            if len(raw_path) + (1 + len(query) if query else 0) > MAX_URI_BYTES:
                error = UriTooLongHttpError()
                await error_response(error.status_code, error.errors)(scope, receive, send)
                return
        await self.app(scope, receive, send)
