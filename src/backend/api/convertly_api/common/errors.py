"""The one error body of every 4xx/5xx response: its model, error codes and classes.

Every error is ``{trace, status_code, errors: [{code, message, more_info, target}]}``: `trace`
is the request id (also in ``X-Request-ID``), and each `code` is an `ErrorCode`. Validation
errors are ``400``, never FastAPI's default ``422``. Redis being unreachable is ``503`` with
``Retry-After``.

Each code returned as an HTTP failure has a subclass of `ApiError` that carries its
status, code and default message. Endpoint code raises them (``raise NotFoundHttpError("File")``),
a core error (`ConvertlyError`) is answered as the class `CORE_ERRORS` gives its code, and
routes document theirs with ``responses=error_responses(...)``. The exception handlers that
turn every error into this body are in `common.handlers`.
"""

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Literal, Self

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from convertly_api.common.cookies import clear_cookie_header
from convertly_api.common.urls import API_V1
from convertly_core.errors import ErrorCode
from convertly_core.framework.catalog import targets_for
from convertly_core.infra.logs import request_id
from convertly_core.settings import DEFAULT_ERROR_DOCS_URL, settings

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from convertly_core import UnsupportedConversionError
    from convertly_core.framework.catalog import FilterProblem

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS: Final = 5
EXAMPLE_TRACE: Final = "8f14e45f-ceea-467f-a8c5-5c5e7b5a1e9d"


def more_info(code: ErrorCode) -> str:
    """The section of `ERROR_DOCS_URL` (``docs/error-codes.md``) that explains `code`."""
    return f"{settings.error_docs_url}#{code.value}"


class ErrorTargetOut(BaseModel):
    """What the error is about."""

    type: Literal["field", "parameter", "header"] = Field(examples=["field"])
    name: str = Field(
        description='Dotted path, e.g. "options.quality".', examples=["options.quality"]
    )


class ErrorOut(BaseModel):
    """One problem with the request."""

    code: ErrorCode = Field(examples=["invalid_field"])
    message: str = Field(
        description="A complete sentence for developers.",
        examples=["`options.quality`: Input should be less than or equal to 100."],
    )
    more_info: str = Field(
        description="Link to the section of the error-codes page that explains this `code`.",
        examples=[f"{DEFAULT_ERROR_DOCS_URL}#invalid_field"],
    )
    target: ErrorTargetOut | None = Field(
        None, examples=[{"type": "field", "name": "options.quality"}]
    )


class ErrorResponseOut(BaseModel):
    """The body of every 4xx/5xx response."""

    trace: str = Field(
        description="The request id, as in the X-Request-ID header.", examples=[EXAMPLE_TRACE]
    )
    status_code: int = Field(examples=[400])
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


class UnknownFilterValueHttpError(InvalidFieldHttpError):
    """``400``: a catalog filter names a format, category or converter that does not exist."""

    message = "A filter names something unknown."
    target = ErrorTargetOut(type="parameter", name="source")

    def __init__(self, problems: Sequence[FilterProblem]) -> None:
        """One error per unknown filter value, each naming its query parameter."""
        errors = [
            error_out(
                ErrorCode.INVALID_FIELD,
                f"Unknown {p.kind} `{p.value}` in `{p.field}`."
                + (f" Did you mean: {', '.join(p.suggestions)}?" if p.suggestions else ""),
                ErrorTargetOut(type="parameter", name=p.field),
            )
            for p in problems
        ]
        super().__init__(
            errors[0].message if errors else None, target=errors[0].target if errors else None
        )
        self.errors = errors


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
        return cls(f"{sentence(str(exc))}{hint}")


class BatchNotSupportedHttpError(BadRequestHttpError):
    """``400``: more than one target in one conversion."""

    code = ErrorCode.BATCH_NOT_SUPPORTED
    message = f"Only one target per conversion; for several, use `POST {API_V1}/batches`."
    target = ErrorTargetOut(type="field", name="targets")


class BatchTooLargeHttpError(BadRequestHttpError):
    """``400``: the batch has more items or source bytes than its limits allow."""

    code = ErrorCode.BATCH_TOO_LARGE
    message = (
        "The batch is too large; see `max_batch_items` and `max_batch_bytes` in "
        f"`GET {API_V1}/limits`."
    )


class ItemHttpError(ApiError):
    """The errors of one batch item, each target prefixed with the item's path.

    Raised with the status and errors of the error the item caused (`of`), so a batch reports an
    invalid item exactly as ``POST /conversions`` would, only naming which item it is.
    """

    def __init__(self, status_code: int, errors: list[ErrorOut]) -> None:
        super().__init__(errors[0].message if errors else None)
        self.status_code = status_code
        self.errors = errors


class SessionExpiredHttpError(ApiError):
    """``401``: the credential is forged or its session expired."""

    status_code = HTTPStatus.UNAUTHORIZED
    code = ErrorCode.SESSION_EXPIRED
    message = f"The session expired or is not valid. Get a new one from `GET {API_V1}/session`."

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


class ResultNotReadyHttpError(ApiError):
    """``409``: the conversion has not succeeded, so there is no result to share."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.RESULT_NOT_READY
    message = "The conversion has no result yet."


class BatchNotFinishedHttpError(ApiError):
    """``409``: the batch still has unfinished items, so its archive is not ready."""

    status_code = HTTPStatus.CONFLICT
    code = ErrorCode.BATCH_NOT_FINISHED
    message = "The batch has not finished yet."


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


class StorageQuotaExceededHttpError(ApiError):
    """``413``: the upload would take the session past its storage quota."""

    status_code = HTTPStatus.CONTENT_TOO_LARGE
    code = ErrorCode.STORAGE_QUOTA_EXCEEDED
    message = "This session's storage is full; delete files or wait for them to expire."


class InvalidInputHttpError(ApiError):
    """``415``: the file is not one Convertly can read."""

    status_code = HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    code = ErrorCode.INVALID_INPUT
    message = "The file is not in a format Convertly can read."


class PasswordRequiredHttpError(BadRequestHttpError):
    """A conversion input requires a password."""

    code = ErrorCode.PASSWORD_REQUIRED
    message = "This PDF requires a password."


class WrongPasswordHttpError(BadRequestHttpError):
    """The supplied password could not open the conversion input."""

    code = ErrorCode.WRONG_PASSWORD
    message = "The password could not open this PDF."


class RateLimitedHttpError(ApiError):
    """``429``: too many requests in this minute; ``Retry-After`` says when the window ends."""

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    code = ErrorCode.RATE_LIMITED
    message = "Too many requests; slow down."

    def __init__(self, retry_after: int, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(headers={**(headers or {}), "Retry-After": str(retry_after)})


class ActiveConversionsLimitHttpError(ApiError):
    """``429``: the session already has its limit of queued and running conversions."""

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    code = ErrorCode.ACTIVE_CONVERSIONS_LIMIT
    message = "Too many conversions are queued or running; wait for one to finish."

    def __init__(self) -> None:
        super().__init__(headers={"Retry-After": str(RETRY_AFTER_SECONDS)})


class OpenBatchesLimitHttpError(ApiError):
    """``429``: the session already has its limit of unfinished batches."""

    status_code = HTTPStatus.TOO_MANY_REQUESTS
    code = ErrorCode.OPEN_BATCHES_LIMIT
    message = (
        "Too many batches are unfinished; wait for one to finish. See `max_open_batches` in "
        f"`GET {API_V1}/limits`."
    )

    def __init__(self) -> None:
        super().__init__(headers={"Retry-After": str(RETRY_AFTER_SECONDS)})


class ConversionFailedHttpError(ApiError):
    """``500``: the converter crashed; our side, not the client's."""

    code = ErrorCode.CONVERSION_FAILED
    message = "The conversion failed."


def missing_tool_message(converter: str) -> str:
    """Why `converter` cannot run: a single conversion's ``501`` and a batch's failed pair."""
    return f"No worker can run {converter} right now."


class MissingToolHttpError(ApiError):
    """``501``: every queue has live workers and none can run the converter."""

    status_code = HTTPStatus.NOT_IMPLEMENTED
    code = ErrorCode.MISSING_TOOL
    message = "No worker can run this conversion right now."
    target = ErrorTargetOut(type="field", name="targets.0")

    def __init__(self, converter: str | None = None) -> None:
        super().__init__(missing_tool_message(converter) if converter is not None else None)


class ServiceUnavailableHttpError(ApiError):
    """``503`` with ``Retry-After``; one error per message."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    code = ErrorCode.SERVICE_UNAVAILABLE
    message = "The service is temporarily unavailable. Retry later."

    def __init__(self, *messages: str) -> None:
        first, *more = messages or (None,)
        super().__init__(first, headers={"Retry-After": str(RETRY_AFTER_SECONDS)})
        self.errors += [error_out(self.code, m) for m in more if m]


class StorageFullHttpError(ServiceUnavailableHttpError):
    """``503``: too little free disk space to take an upload; the file is never read."""

    code = ErrorCode.STORAGE_FULL
    message = "The server is low on disk space; try again later."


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
        PasswordRequiredHttpError,
        WrongPasswordHttpError,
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


def sentence(text: str) -> str:
    """`text` stripped, ending in a full stop unless it already ends a sentence."""
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def core_error_code(code: str) -> ErrorCode:
    """The `ErrorCode` for a core error code; unknown ones are internal errors, logged."""
    try:
        return ErrorCode(code)
    except ValueError:
        logger.error("Unknown core error code %r answered as internal_error", code)  # noqa: TRY400 - no traceback wanted
        return ErrorCode.INTERNAL_ERROR
