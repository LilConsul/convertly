"""CSRF guard: a write that authenticates by cookie must carry `X-Requested-With`."""

from typing import TYPE_CHECKING, Final

from starlette.datastructures import Headers
from starlette.requests import cookie_parser

from convertly_api.common.cookies import COOKIE_NAME, bearer_token
from convertly_api.common.errors import CsrfHeaderMissingHttpError, error_response
from convertly_api.common.urls import API_ROOT

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

CSRF_HEADER: Final = "X-Requested-With"
_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})


class CsrfMiddleware:
    """Pure ASGI middleware: answers `403 csrf_header_missing` without reading the body.

    The value of the header is not checked: a custom header forces a CORS preflight for
    cross-origin requests, which is all the rule needs. Bearer requests are exempt, because a
    browser never attaches them by itself.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and self._refuses(scope):
            error = CsrfHeaderMissingHttpError()
            await error_response(error.status_code, error.errors)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _refuses(scope: Scope) -> bool:
        if scope["method"] in _SAFE_METHODS or not scope["path"].startswith(f"{API_ROOT}/"):
            return False
        headers = Headers(scope=scope)
        if COOKIE_NAME not in cookie_parser(headers.get("cookie", "")):
            return False
        if bearer_token(headers.get("authorization", "")) is not None:
            return False
        return not headers.get(CSRF_HEADER, "")
