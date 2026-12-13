"""Request ids: accept or generate ``X-Request-ID``, echo it, log it, and catch the unexpected."""

import logging
import re
import uuid
from typing import TYPE_CHECKING, Final

from starlette.datastructures import Headers, MutableHeaders

from convertly_api.common.handlers import internal_error_response
from convertly_core.infra.logs import request_id

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

HEADER: Final = "X-Request-ID"
_VALID_ID: Final = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def pick_request_id(value: str | None) -> str:
    """The client's id when it is 1-128 safe characters, otherwise a new UUID4."""
    if value is not None and _VALID_ID.match(value):
        return value
    return str(uuid.uuid4())


class RequestIdMiddleware:
    """Pure ASGI middleware, outermost but for Starlette's own error middleware.

    Sets `convertly_core.infra.logs.request_id` for the request (log lines and the error `trace`),
    adds ``X-Request-ID`` to the response, and answers an unhandled exception with the
    standard ``500`` body after logging it, so even a crash carries the request id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = pick_request_id(Headers(scope=scope).get(HEADER))
        token = request_id.set(rid)
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message)[HEADER] = rid
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            logger.exception("Unhandled error")
            if started:
                raise
            await internal_error_response()(scope, receive, send_with_id)
        finally:
            request_id.reset(token)
