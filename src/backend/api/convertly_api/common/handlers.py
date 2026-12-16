"""The exception handlers that turn every error into the one error body (`common.errors`).

`install` registers them on the app: our `ApiError`s, FastAPI's validation errors (``400``,
never ``422``), Starlette's own HTTP errors, core errors (`ConvertlyError`, answered as
`CORE_ERRORS` says) and Redis being unreachable (``503`` with ``Retry-After``). Each response
keeps a session cookie the request issued, so a session created by a failing request survives.
"""

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Literal

from fastapi.exceptions import RequestValidationError
from redis.exceptions import (
    BusyLoadingError,
    OutOfMemoryError,
    ReadOnlyError,
)
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
)
from redis.exceptions import (
    TimeoutError as RedisTimeoutError,
)
from starlette.exceptions import HTTPException as StarletteHTTPException

from convertly_api.common.cookies import SESSION_COOKIE_STATE
from convertly_api.common.errors import (
    CORE_ERRORS,
    ApiError,
    ErrorCode,
    ErrorOut,
    ErrorTargetOut,
    ServiceUnavailableHttpError,
    UnsupportedHttpError,
    error_out,
    error_response,
    sentence,
)
from convertly_core import ConvertlyError, InvalidOptionsError, UnsupportedConversionError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

# Redis errors that mean "unavailable right now", not "our bug": answered with 503.
REDIS_UNAVAILABLE: Final = (
    RedisConnectionError,
    RedisTimeoutError,
    BusyLoadingError,
    OutOfMemoryError,
    ReadOnlyError,
)


# Our own errors are `ApiError`s and carry their code. Starlette's (an unknown route, a wrong
# method) are plain HTTPExceptions: this gives them the `code` the error body needs, which
# `HTTPStatus` cannot. Any other status falls back to invalid_request / internal_error.
_STATUS_CODE: Final[Mapping[int, ErrorCode]] = {
    HTTPStatus.NOT_FOUND: ErrorCode.NOT_FOUND,
    HTTPStatus.METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
}


_LOCATION_TYPE: Final[Mapping[str, Literal["field", "parameter", "header"]]] = {
    "body": "field",
    "query": "parameter",
    "path": "parameter",
    "cookie": "parameter",
    "header": "header",
}


def _validation_error(error: Mapping[str, object]) -> ErrorOut:
    raw_loc = error.get("loc")
    loc = [str(part) for part in raw_loc] if isinstance(raw_loc, list | tuple) else []
    kind = _LOCATION_TYPE.get(loc[0], "field") if loc else "field"
    name = ".".join(loc[1:] if loc and loc[0] in _LOCATION_TYPE else loc)
    error_type = str(error.get("type", ""))
    message = str(error.get("msg", "Invalid value"))
    if error_type == "json_invalid":
        return error_out(ErrorCode.INVALID_REQUEST, "The request body is not valid JSON.")
    code = ErrorCode.MISSING_FIELD if error_type == "missing" else ErrorCode.INVALID_FIELD
    target = ErrorTargetOut(type=kind, name=name) if name else None
    return error_out(code, sentence(f"`{name or 'body'}`: {message}"), target)


def _option_errors(exc: InvalidOptionsError) -> Iterable[ErrorOut]:
    for detail in exc.errors:
        name = ".".join(["options", *(str(part) for part in detail["loc"])])
        yield error_out(
            ErrorCode.INVALID_OPTIONS,
            sentence(f"`{name}`: {detail['msg']}"),
            ErrorTargetOut(type="field", name=name),
        )


def _keep_session_cookie(request: Request, response: JSONResponse) -> JSONResponse:
    """Send the session cookie the request set (`sessions.dependencies.set_cookie`) here too.

    An error response is built anew, so without this a session the request created would be
    lost with it. A response that already sets a cookie (one clearing it) is left as it is.
    """
    cookie = getattr(request.state, SESSION_COOKIE_STATE, None)
    if isinstance(cookie, str) and "set-cookie" not in response.headers:
        response.headers.append("set-cookie", cookie)
    return response


async def _on_api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)  # noqa: S101 - registered for ApiError only
    return _keep_session_cookie(request, error_response(exc.status_code, exc.errors, exc.headers))


async def _on_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registered for it only
    errors = [_validation_error(e) for e in exc.errors()] or [
        error_out(ErrorCode.INVALID_REQUEST, "The request is not valid.")
    ]
    return _keep_session_cookie(request, error_response(HTTPStatus.BAD_REQUEST, errors))


async def _on_http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for it only
    status = exc.status_code
    fallback = (
        ErrorCode.INTERNAL_ERROR
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR
        else ErrorCode.INVALID_REQUEST
    )
    code = _STATUS_CODE.get(status, fallback)
    detail = exc.detail or HTTPStatus(status).phrase
    response = error_response(status, [error_out(code, sentence(detail))], exc.headers)
    return _keep_session_cookie(request, response)


def core_errors_out(exc: ConvertlyError) -> tuple[int, list[ErrorOut]]:
    """The status and error body entries a core error is answered with."""
    error = CORE_ERRORS.get(exc.code, ApiError)
    if isinstance(exc, InvalidOptionsError) and exc.errors:
        return error.status_code, list(_option_errors(exc))
    if isinstance(exc, UnsupportedConversionError):
        return error.status_code, UnsupportedHttpError.of(exc).errors
    if error.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        logger.error(f"Core error {exc.code} while handling a request")
    return error.status_code, [error_out(error.code, sentence(str(exc)), error.target)]


def _core_error_response(exc: ConvertlyError) -> JSONResponse:
    return error_response(*core_errors_out(exc))


async def _on_core_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ConvertlyError)  # noqa: S101 - registered for it only
    return _keep_session_cookie(request, _core_error_response(exc))


async def _on_redis_unavailable(request: Request, exc: Exception) -> JSONResponse:
    logger.warning(f"Redis unavailable: {type(exc).__name__}")
    error = ServiceUnavailableHttpError()
    response = error_response(error.status_code, error.errors, error.headers)
    return _keep_session_cookie(request, response)


def internal_error_response() -> JSONResponse:
    """The ``500`` response for an unexpected exception; never reveals its details."""
    error = ApiError()
    return error_response(error.status_code, error.errors)


def install(app: FastAPI) -> None:
    """Register the handlers that turn every error into the error body."""
    app.add_exception_handler(ApiError, _on_api_error)
    app.add_exception_handler(RequestValidationError, _on_validation_error)
    app.add_exception_handler(StarletteHTTPException, _on_http_error)
    app.add_exception_handler(ConvertlyError, _on_core_error)
    for exc_type in REDIS_UNAVAILABLE:
        app.add_exception_handler(exc_type, _on_redis_unavailable)
