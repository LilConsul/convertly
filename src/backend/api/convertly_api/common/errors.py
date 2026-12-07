"""The one error body of every 4xx/5xx response, and the handlers that produce it.

Every error is ``{trace, status_code, errors: [{code, message, more_info, target}]}``: `trace`
is the request id (also in ``X-Request-ID``), and each `code` is an `ErrorCode`. Validation
errors are ``400``, never FastAPI's default ``422``. Core errors (`ConvertlyError`) map to a
status through `CORE_STATUS`; Redis being unreachable is ``503`` with ``Retry-After``.
"""

import logging
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Literal

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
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

from convertly_core import ConvertlyError, InvalidOptionsError
from convertly_core.infra.logs import request_id

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from fastapi import FastAPI, Request

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS: Final = 5
ERROR_DOCS_URL: Final = "/api/docs#errors"

# Redis errors that mean "unavailable right now", not "our bug": answered with 503.
REDIS_UNAVAILABLE: Final = (
    RedisConnectionError,
    RedisTimeoutError,
    BusyLoadingError,
    OutOfMemoryError,
    ReadOnlyError,
)


class ErrorCode(StrEnum):
    """Stable machine-readable reasons. Adding one is a breaking change to the contract."""

    INVALID_REQUEST = "invalid_request"
    MISSING_FIELD = "missing_field"
    INVALID_FIELD = "invalid_field"
    INVALID_OPTIONS = "invalid_options"
    UNSUPPORTED = "unsupported"
    BATCH_NOT_SUPPORTED = "batch_not_supported"
    INVALID_INPUT = "invalid_input"
    INPUT_TOO_LARGE = "input_too_large"
    MISSING_TOOL = "missing_tool"
    TIMEOUT = "timeout"
    OUTPUT_EXISTS = "output_exists"
    CONVERSION_FAILED = "conversion_failed"
    SESSION_EXPIRED = "session_expired"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    FILE_IN_USE = "file_in_use"
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    REQUEST_IN_PROGRESS = "request_in_progress"
    SERVICE_UNAVAILABLE = "service_unavailable"
    INTERNAL_ERROR = "internal_error"


# Core error code -> HTTP status, when the API itself raises a core error.
CORE_STATUS: Final[Mapping[str, int]] = {
    "invalid_options": 400,
    "unsupported": 400,
    "invalid_input": 415,
    "input_too_large": 413,
    "missing_tool": 501,
    "timeout": 504,  # a tool ran too long; the API never runs tools, kept for completeness
    "output_exists": 409,  # only when overwrite is off, which the API and worker never do
    "conversion_failed": 500,  # the converter crashed: our side, not the client's
}

_STATUS_CODE: Final[Mapping[int, ErrorCode]] = {
    400: ErrorCode.INVALID_REQUEST,
    401: ErrorCode.SESSION_EXPIRED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    413: ErrorCode.INPUT_TOO_LARGE,
    415: ErrorCode.INVALID_INPUT,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


def more_info(code: ErrorCode) -> str:
    """Where `code` is documented."""
    return f"{ERROR_DOCS_URL}-{code.value}"


class ErrorTargetOut(BaseModel):
    """What the error is about."""

    type: Literal["field", "parameter", "header"]
    name: str = Field(description='Dotted path, e.g. "options.quality".')


class ErrorOut(BaseModel):
    """One problem with the request."""

    code: ErrorCode
    message: str = Field(description="A complete sentence for developers.")
    more_info: str = Field(description="Link to the documentation of `code`.")
    target: ErrorTargetOut | None = None


class ErrorResponseOut(BaseModel):
    """The body of every 4xx/5xx response."""

    trace: str = Field(description="The request id, as in the X-Request-ID header.")
    status_code: int
    errors: list[ErrorOut]


def error_out(code: ErrorCode, message: str, target: ErrorTargetOut | None = None) -> ErrorOut:
    """An `ErrorOut` with its documentation link."""
    return ErrorOut(code=code, message=message, more_info=more_info(code), target=target)


class ApiError(Exception):
    """An error response raised from endpoint code: status, errors and extra headers."""

    def __init__(
        self,
        status: int,
        code: ErrorCode,
        message: str,
        *,
        target: ErrorTargetOut | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.errors = [error_out(code, message, target)]
        self.headers = dict(headers or {})


def not_found(what: str) -> ApiError:
    """``404``: unknown id, or another session's resource (never revealed as such)."""
    return ApiError(404, ErrorCode.NOT_FOUND, f"{what} not found.")


def unavailable(message: str, *more: str) -> ApiError:
    """``503`` with ``Retry-After``; one error per message."""
    error = ApiError(
        503,
        ErrorCode.SERVICE_UNAVAILABLE,
        message,
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )
    error.errors += [error_out(ErrorCode.SERVICE_UNAVAILABLE, m) for m in more]
    return error


def error_response(
    status: int, errors: Sequence[ErrorOut], headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """The JSON response for `errors`, traced with the current request id."""
    body = ErrorResponseOut(trace=request_id.get() or "-", status_code=status, errors=list(errors))
    return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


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
    return error_out(code, _sentence(f"`{name or 'body'}`: {message}"), target)


def _option_errors(exc: InvalidOptionsError) -> Iterable[ErrorOut]:
    for detail in exc.errors:
        name = ".".join(["options", *(str(part) for part in detail["loc"])])
        yield error_out(
            ErrorCode.INVALID_OPTIONS,
            _sentence(f"`{name}`: {detail['msg']}"),
            ErrorTargetOut(type="field", name=name),
        )


def core_error_status(exc: ConvertlyError) -> int:
    """The HTTP status for a core error raised while handling a request."""
    return CORE_STATUS.get(exc.code, 500)


def core_error_code(code: str) -> ErrorCode:
    """The `ErrorCode` for a core error code; unknown ones are internal errors."""
    try:
        return ErrorCode(code)
    except ValueError:
        return ErrorCode.INTERNAL_ERROR


async def _on_api_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)  # noqa: S101 - registered for ApiError only
    return error_response(exc.status, exc.errors, exc.headers)


async def _on_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registered for it only
    errors = [_validation_error(e) for e in exc.errors()] or [
        error_out(ErrorCode.INVALID_REQUEST, "The request is not valid.")
    ]
    return error_response(400, errors)


async def _on_http_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for it only
    status = exc.status_code
    fallback = ErrorCode.INTERNAL_ERROR if status >= 500 else ErrorCode.INVALID_REQUEST  # noqa: PLR2004
    code = _STATUS_CODE.get(status, fallback)
    detail = exc.detail or HTTPStatus(status).phrase
    return error_response(status, [error_out(code, _sentence(detail))], exc.headers)


async def _on_core_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ConvertlyError)  # noqa: S101 - registered for it only
    if isinstance(exc, InvalidOptionsError) and exc.errors:
        return error_response(400, list(_option_errors(exc)))
    status = core_error_status(exc)
    if status >= 500:  # noqa: PLR2004
        logger.error(f"Core error {exc.code} while handling a request")
    return error_response(status, [error_out(core_error_code(exc.code), _sentence(str(exc)))])


async def _on_redis_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    logger.warning(f"Redis unavailable: {type(exc).__name__}")
    error = unavailable("The service is temporarily unavailable. Retry later.")
    return error_response(error.status, error.errors, error.headers)


def internal_error_response() -> JSONResponse:
    """The ``500`` response for an unexpected exception; never reveals its details."""
    return error_response(
        500, [error_out(ErrorCode.INTERNAL_ERROR, "Something went wrong on our side.")]
    )


def install(app: FastAPI) -> None:
    """Register the handlers that turn every error into the error body."""
    app.add_exception_handler(ApiError, _on_api_error)
    app.add_exception_handler(RequestValidationError, _on_validation_error)
    app.add_exception_handler(StarletteHTTPException, _on_http_error)
    app.add_exception_handler(ConvertlyError, _on_core_error)
    for exc_type in REDIS_UNAVAILABLE:
        app.add_exception_handler(exc_type, _on_redis_unavailable)
