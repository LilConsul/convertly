"""The one error body of every 4xx/5xx response, and the handlers that produce it.

Every error is ``{trace, status_code, errors: [{code, message, more_info, target}]}``: `trace`
is the request id (also in ``X-Request-ID``), and each `code` is an `ErrorCode`. Validation
errors are ``400``, never FastAPI's default ``422``. Redis being unreachable is ``503`` with
``Retry-After``.

Every `ErrorCode` has a subclass of `ApiError` (itself an `HTTPException`) that carries its
status, code and default message. Endpoint code raises them (``raise NotFoundHttpError("File")``),
a core error (`ConvertlyError`) is answered as the class `CORE_ERRORS` gives its code, and
routes document theirs with ``responses=error_responses(...)``.
"""

import logging
from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Literal, Self

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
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

from convertly_api.common.cookies import SESSION_COOKIE_STATE, clear_cookie_header
from convertly_core import ConvertlyError, InvalidOptionsError, UnsupportedConversionError
from convertly_core.framework.catalog import targets_for
from convertly_core.infra.logs import request_id

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from fastapi import FastAPI, Request

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS: Final = 5
EXAMPLE_TRACE: Final = "8f14e45f-ceea-467f-a8c5-5c5e7b5a1e9d"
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
    DIGEST_MISMATCH = "digest_mismatch"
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
    CSRF_HEADER_MISSING = "csrf_header_missing"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    FILE_IN_USE = "file_in_use"
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    REQUEST_IN_PROGRESS = "request_in_progress"
    SERVICE_UNAVAILABLE = "service_unavailable"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    INTERNAL_ERROR = "internal_error"


# Our own errors are `ApiError`s and carry their code. Starlette's (an unknown route, a wrong
# method) are plain HTTPExceptions: this gives them the `code` the error body needs, which
# `HTTPStatus` cannot. Any other status falls back to invalid_request / internal_error.
_STATUS_CODE: Final[Mapping[int, ErrorCode]] = {
    HTTPStatus.NOT_FOUND: ErrorCode.NOT_FOUND,
    HTTPStatus.METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
}


def more_info(code: ErrorCode) -> str:
    """Where `code` is documented."""
    return f"{ERROR_DOCS_URL}-{code.value}"


class ErrorTargetOut(BaseModel):
    """What the error is about."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"type": "field", "name": "options.quality"}]}
    )

    type: Literal["field", "parameter", "header"]
    name: str = Field(description='Dotted path, e.g. "options.quality".')


class ErrorOut(BaseModel):
    """One problem with the request."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "code": "invalid_field",
                    "message": "`options.quality`: Input should be less than or equal to 100.",
                    "more_info": "/api/docs#errors-invalid_field",
                    "target": {"type": "field", "name": "options.quality"},
                }
            ]
        }
    )

    code: ErrorCode
    message: str = Field(description="A complete sentence for developers.")
    more_info: str = Field(description="Link to the documentation of `code`.")
    target: ErrorTargetOut | None = None


class ErrorResponseOut(BaseModel):
    """The body of every 4xx/5xx response."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "trace": EXAMPLE_TRACE,
                    "status_code": 400,
                    "errors": [
                        {
                            "code": "invalid_field",
                            "message": "`options.quality`: Input should be less than or equal to 100.",
                            "more_info": "/api/docs#errors-invalid_field",
                            "target": {"type": "field", "name": "options.quality"},
                        }
                    ],
                }
            ]
        }
    )

    trace: str = Field(description="The request id, as in the X-Request-ID header.")
    status_code: int
    errors: list[ErrorOut]


ERROR_RESPONSE_REF: Final = {"$ref": f"#/components/schemas/{ErrorResponseOut.__name__}"}


def error_out(code: ErrorCode, message: str, target: ErrorTargetOut | None = None) -> ErrorOut:
    """An `ErrorOut` with its documentation link."""
    return ErrorOut(code=code, message=message, more_info=more_info(code), target=target)


class ApiError(HTTPException):
    """Base of every error raised from endpoint code; each subclass fixes its status and code.

    A subclass sets `status_code`, `code` and a default `message` (and may set a default
    `target`); raising it needs at most a more precise message, a target or extra headers.
    """

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    message: str = "Something went wrong on our side."
    target: ErrorTargetOut | None = None

    def __init__(
        self,
        message: str | None = None,
        *,
        target: ErrorTargetOut | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.message = message or type(self).message
        self.target = target or type(self).target
        super().__init__(type(self).status_code, self.message, dict(headers or {}))
        self.errors = [error_out(self.code, self.message, self.target)]


class BadRequestHttpError(ApiError):
    """``400``: the request is malformed."""

    status_code = HTTPStatus.BAD_REQUEST
    code = ErrorCode.INVALID_REQUEST
    message = "The request is not valid."


class MissingFieldHttpError(BadRequestHttpError):
    """``400``: a required field is missing."""

    code = ErrorCode.MISSING_FIELD
    message = "A required field is missing."


class MalformedBodyHttpError(BadRequestHttpError):
    """``400``: the upload body is not a well-formed ``multipart/form-data`` body."""

    message = "The multipart body is malformed."


class UnsupportedContentTypeHttpError(BadRequestHttpError):
    """``400``: the body is neither JSON nor ``multipart/form-data``."""

    message = "The body must be `application/json` or `multipart/form-data`."
    target = ErrorTargetOut(type="header", name="Content-Type")


class MissingFilePartHttpError(MissingFieldHttpError):
    """``400``: the multipart body has no ``file`` part."""

    message = "The `file` part is missing."
    target = ErrorTargetOut(type="field", name="file")


class InvalidFieldHttpError(BadRequestHttpError):
    """``400``: a field, parameter or header has an invalid value."""

    code = ErrorCode.INVALID_FIELD
    message = "A field has an invalid value."


class InvalidPageTokenHttpError(InvalidFieldHttpError):
    """``400``: the ``start`` page token is not one a list response gave."""

    message = "The `start` page token is not valid; use a `next` link from a list response."
    target = ErrorTargetOut(type="parameter", name="start")


class InvalidDigestHttpError(InvalidFieldHttpError):
    """``400``: the ``Content-Digest`` header is not a valid ``sha-256`` digest."""

    message = "The `Content-Digest` header is not a valid `sha-256` digest."
    target = ErrorTargetOut(type="header", name="Content-Digest")


class DigestMismatchHttpError(BadRequestHttpError):
    """``400``: the uploaded file does not match its ``Content-Digest``."""

    code = ErrorCode.DIGEST_MISMATCH
    message = "The file does not match its `Content-Digest`."


class InvalidOptionsHttpError(BadRequestHttpError):
    """``400``: the converter's options are not valid."""

    code = ErrorCode.INVALID_OPTIONS
    message = "The options are not valid for this converter."


class UnsupportedHttpError(BadRequestHttpError):
    """``400``: no converter turns the source into the target."""

    code = ErrorCode.UNSUPPORTED
    message = "This conversion is not supported."
    target = ErrorTargetOut(type="field", name="targets.0")

    @classmethod
    def of(cls, exc: UnsupportedConversionError) -> Self:
        """The core error plus what to try instead: the source's targets, or close names.

        The targets are every registered one, whatever this API image could run itself: the
        workers run conversions, and one no live worker can run is answered with ``501``.
        """
        hint = ""
        if exc.source is not None:
            if found := sorted({t.format for t in targets_for(exc.source)}):
                hint = f" {exc.source} converts to: {', '.join(found)}."
        elif exc.suggestions:
            hint = f" Did you mean: {', '.join(exc.suggestions)}?"
        return cls(f"{_sentence(str(exc))}{hint}")


class BatchNotSupportedHttpError(BadRequestHttpError):
    """``400``: more than one target in one conversion."""

    code = ErrorCode.BATCH_NOT_SUPPORTED
    message = "Only one target per conversion is supported for now."
    target = ErrorTargetOut(type="field", name="targets")


class SessionExpiredHttpError(ApiError):
    """``401``: the credential is forged or its session expired."""

    status_code = HTTPStatus.UNAUTHORIZED
    code = ErrorCode.SESSION_EXPIRED
    message = "The session expired or is not valid. Get a new one from `GET /api/v1/session`."

    def __init__(self, *, clear_cookie: bool = False) -> None:
        """`clear_cookie` removes the session cookie, for a credential that came from it."""
        super().__init__(headers={"Set-Cookie": clear_cookie_header()} if clear_cookie else None)


class CsrfHeaderMissingHttpError(ApiError):
    """``403``: a cookie-authenticated write lacks the `X-Requested-With` header."""

    status_code = HTTPStatus.FORBIDDEN
    code = ErrorCode.CSRF_HEADER_MISSING
    message = "State-changing requests need the `X-Requested-With` header."
    target = ErrorTargetOut(type="header", name="X-Requested-With")


class NotFoundHttpError(ApiError):
    """``404``: unknown id, or another session's resource (never revealed as such)."""

    status_code = HTTPStatus.NOT_FOUND
    code = ErrorCode.NOT_FOUND
    message = "Not found."

    def __init__(self, what: str | None = None) -> None:
        super().__init__(f"{what} not found." if what is not None else None)


class FileInUseHttpError(ApiError):
    """``409``: a conversion still uses the file."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.FILE_IN_USE
    message = "A conversion still uses this file; retry later."


class IdempotencyKeyReusedHttpError(ApiError):
    """``409``: the Idempotency-Key was used with another request body."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.IDEMPOTENCY_KEY_REUSED
    message = "This Idempotency-Key was already used with a different request body."
    target = ErrorTargetOut(type="header", name="Idempotency-Key")


class RequestInProgressHttpError(ApiError):
    """``409``: the first request with this Idempotency-Key still runs."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.REQUEST_IN_PROGRESS
    message = "A request with this Idempotency-Key is still being processed."
    target = ErrorTargetOut(type="header", name="Idempotency-Key")


class OutputExistsHttpError(ApiError):
    """``409``: the output exists and overwrite is off (the API and worker never turn it off)."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.OUTPUT_EXISTS
    message = "The output already exists."


class InputTooLargeHttpError(ApiError):
    """``413``: the upload is over the size limit."""

    status_code = HTTPStatus.CONTENT_TOO_LARGE
    code = ErrorCode.INPUT_TOO_LARGE
    message = "The file is larger than the upload limit."

    def __init__(self, limit: int | None = None) -> None:
        super().__init__(
            f"The file is larger than the upload limit of {limit} bytes."
            if limit is not None
            else None
        )


class InvalidInputHttpError(ApiError):
    """``415``: the file is not one Convertly can read."""

    status_code = HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    code = ErrorCode.INVALID_INPUT
    message = "The file is not in a format Convertly can read."


class ConversionFailedHttpError(ApiError):
    """``500``: the converter crashed; our side, not the client's."""

    code = ErrorCode.CONVERSION_FAILED
    message = "The conversion failed."


class MissingToolHttpError(ApiError):
    """``501``: every queue has live workers and none can run the converter."""

    status_code = HTTPStatus.NOT_IMPLEMENTED
    code = ErrorCode.MISSING_TOOL
    message = "No worker can run this conversion right now."
    target = ErrorTargetOut(type="field", name="targets.0")

    def __init__(self, converter: str | None = None) -> None:
        super().__init__(
            f"No worker can run {converter} right now." if converter is not None else None
        )


class ServiceUnavailableHttpError(ApiError):
    """``503`` with ``Retry-After``; one error per message."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    code = ErrorCode.SERVICE_UNAVAILABLE
    message = "The service is temporarily unavailable. Retry later."

    def __init__(self, *messages: str) -> None:
        first, *more = messages or (None,)
        super().__init__(first, headers={"Retry-After": str(RETRY_AFTER_SECONDS)})
        self.errors += [error_out(self.code, m) for m in more if m]


class StorageUnavailableHttpError(ServiceUnavailableHttpError):
    """``503``: the file storage failed (disk full, I/O error); the cause is only logged."""

    code = ErrorCode.STORAGE_UNAVAILABLE
    message = "File storage is temporarily unavailable. Retry later."


class ToolTimeoutHttpError(ApiError):
    """``504``: a tool ran too long (the API never runs tools)."""

    status_code = HTTPStatus.GATEWAY_TIMEOUT
    code = ErrorCode.TIMEOUT
    message = "The conversion took too long."


# Core error code -> the API error it is answered with, when the API itself raises a core error.
CORE_ERRORS: Final[Mapping[str, type[ApiError]]] = {
    error.code: error
    for error in (
        InvalidOptionsHttpError,
        UnsupportedHttpError,
        InvalidInputHttpError,
        InputTooLargeHttpError,
        MissingToolHttpError,
        ToolTimeoutHttpError,
        OutputExistsHttpError,
        ConversionFailedHttpError,
    )
}


def error_example(error: type[ApiError]) -> dict[str, Any]:
    """An example error body for `error`: its default message, traced with `EXAMPLE_TRACE`."""
    body = ErrorResponseOut(
        trace=EXAMPLE_TRACE,
        status_code=error.status_code,
        errors=[error_out(error.code, error.message, error.target)],
    )
    return {"value": body.model_dump(mode="json")}


def error_responses(*errors: type[ApiError]) -> dict[int | str, dict[str, Any]]:
    """The OpenAPI `responses` for the errors a route can answer with, each as the error body.

    Each error is documented with its default message and an example body keyed by its code;
    errors that share a status share one entry.
    """
    lines: dict[int, list[str]] = {}
    examples: dict[int, dict[str, Any]] = {}
    for error in errors:
        line = f"`{error.code}`: {error.message}"
        if line not in lines.setdefault(error.status_code, []):
            lines[error.status_code].append(line)
        examples.setdefault(error.status_code, {}).setdefault(error.code, error_example(error))
    return {
        status: {
            "description": "<br>".join(described),
            # Always JSON, also on a route whose own responses are another media type.
            "content": {
                "application/json": {"schema": ERROR_RESPONSE_REF, "examples": examples[status]}
            },
        }
        for status, described in lines.items()
    }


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


def core_error_code(code: str) -> ErrorCode:
    """The `ErrorCode` for a core error code; unknown ones are internal errors."""
    try:
        return ErrorCode(code)
    except ValueError:
        return ErrorCode.INTERNAL_ERROR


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
    response = error_response(status, [error_out(code, _sentence(detail))], exc.headers)
    return _keep_session_cookie(request, response)


def _core_error_response(exc: ConvertlyError) -> JSONResponse:
    error = CORE_ERRORS.get(exc.code, ApiError)
    if isinstance(exc, InvalidOptionsError) and exc.errors:
        return error_response(error.status_code, list(_option_errors(exc)))
    if isinstance(exc, UnsupportedConversionError):
        return error_response(error.status_code, UnsupportedHttpError.of(exc).errors)
    if error.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        logger.error(f"Core error {exc.code} while handling a request")
    return error_response(error.status_code, [error_out(error.code, _sentence(str(exc)))])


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
