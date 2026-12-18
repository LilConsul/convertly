"""Error family. Each error has a stable `code`; the CLI and API map codes to exit/HTTP status."""

from enum import StrEnum
from typing import ClassVar, TypedDict

from convertly_core.sizes import human_size


# Lives in the core so the API, worker and scheduler share it; the API publishes it as its
# `ErrorCode` schema (the docstring below is that schema's description).
class ErrorCode(StrEnum):
    """Stable machine-readable reasons. Adding one is a breaking change to the contract."""

    INVALID_REQUEST = "invalid_request"
    MISSING_FIELD = "missing_field"
    INVALID_FIELD = "invalid_field"
    DIGEST_MISMATCH = "digest_mismatch"
    INVALID_OPTIONS = "invalid_options"
    UNSUPPORTED = "unsupported"
    BATCH_NOT_SUPPORTED = "batch_not_supported"
    BATCH_TOO_LARGE = "batch_too_large"
    INVALID_INPUT = "invalid_input"
    INPUT_TOO_LARGE = "input_too_large"
    STORAGE_QUOTA_EXCEEDED = "storage_quota_exceeded"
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
    RESULT_NOT_READY = "result_not_ready"
    BATCH_NOT_FINISHED = "batch_not_finished"
    RATE_LIMITED = "rate_limited"
    ACTIVE_CONVERSIONS_LIMIT = "active_conversions_limit"
    OPEN_BATCHES_LIMIT = "open_batches_limit"
    SERVICE_UNAVAILABLE = "service_unavailable"
    STORAGE_FULL = "storage_full"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    INTERNAL_ERROR = "internal_error"


class BatchErrorCode(StrEnum):
    """Why a whole batch failed: stored on the batch (its ``error``), never an HTTP error.

    A code an HTTP error has too keeps its `ErrorCode` value.
    """

    INVALID_INPUT = ErrorCode.INVALID_INPUT.value
    INVALID_OPTIONS = ErrorCode.INVALID_OPTIONS.value
    UNSUPPORTED = ErrorCode.UNSUPPORTED.value
    MISSING_TOOL = ErrorCode.MISSING_TOOL.value
    STORAGE_QUOTA_EXCEEDED = ErrorCode.STORAGE_QUOTA_EXCEEDED.value
    STORAGE_FULL = ErrorCode.STORAGE_FULL.value
    TIMEOUT = ErrorCode.TIMEOUT.value
    INTERNAL_ERROR = ErrorCode.INTERNAL_ERROR.value
    ZIP_UNSAFE = "zip_unsafe"
    ZIP_TOO_LARGE = "zip_too_large"
    UNPACK_LOST = "unpack_lost"


class SkipCode(StrEnum):
    """Why a planned item or pair is not converted, though nothing failed (a `Skipped` code)."""

    SAME_FORMAT = "same_format"
    UNSUPPORTED = ErrorCode.UNSUPPORTED.value
    UNKNOWN_FORMAT = "unknown_format"
    EXISTS = "exists"
    UP_TO_DATE = "up_to_date"


class UnpackErrorCode(StrEnum):
    """Why one zip entry did not become a file of its batch (an entry of ``unpack_errors``)."""

    SKIPPED = "skipped"
    UNKNOWN_FORMAT = "unknown_format"
    STORAGE_QUOTA_EXCEEDED = ErrorCode.STORAGE_QUOTA_EXCEEDED.value


class ErrorDetail(TypedDict):
    """One failed field: where it is and what is wrong. Never holds the input value."""

    loc: tuple[int | str, ...]
    msg: str
    type: str


class ConvertlyError(Exception):
    """Base of every error the core raises.

    Attributes:
        code: Stable machine-readable code; the CLI and API map it to an exit/HTTP status.
    """

    code: ClassVar[str] = "error"


class UnsupportedConversionError(ConvertlyError):
    """No converter handles this source/target pair, or the format is unknown.

    Args:
        message: The error message.
        source: Canonical source format, when both formats are known.
        target: Canonical target format, when both formats are known.
        possible: Available targets of `source`, sorted.
        suggestions: Close matches for an unknown format or converter name, best first.

    Attributes:
        source: Canonical source format, or None.
        target: Canonical target format, or None.
        possible: Available targets of `source`, sorted.
        suggestions: Close matches for an unknown name, best first.
    """

    code = ErrorCode.UNSUPPORTED

    def __init__(
        self,
        message: str,
        *,
        source: str | None = None,
        target: str | None = None,
        possible: tuple[str, ...] = (),
        suggestions: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.source = source
        self.target = target
        self.possible = possible
        self.suggestions = suggestions


class InvalidOptionsError(ConvertlyError):
    """Converter options failed validation.

    Args:
        message: The error message.
        errors: Field locations and messages. Never contains the input values.

    Attributes:
        errors: Field locations and messages, as given.
    """

    code = ErrorCode.INVALID_OPTIONS

    def __init__(self, message: str, errors: list[ErrorDetail]) -> None:
        super().__init__(message)
        self.errors = errors


class InvalidInputError(ConvertlyError):
    """The input file is missing, empty, unrecognised or corrupt."""

    code = ErrorCode.INVALID_INPUT


class InputTooLargeError(ConvertlyError):
    """The input exceeds a configured limit (bytes, pixels)."""

    code = ErrorCode.INPUT_TOO_LARGE


class OutputExistsError(ConvertlyError):
    """The output file exists and overwriting was not requested."""

    code = ErrorCode.OUTPUT_EXISTS


class MissingToolError(ConvertlyError):
    """A Python module the converter needs is not installed."""

    code = ErrorCode.MISSING_TOOL


class ConversionFailedError(ConvertlyError):
    """The converter crashed or produced no output."""

    code = ErrorCode.CONVERSION_FAILED


class ToolTimeoutError(ConvertlyError):
    """An external program ran longer than ``tool_timeout_seconds`` and was killed."""

    code = ErrorCode.TIMEOUT


class ConversionCancelledError(ConvertlyError):
    """The conversion was cancelled while it ran; any external program was stopped."""

    code = "cancelled"


class ZipUnsafeError(ConvertlyError):
    """A zip entry's name would escape the folder it unpacks into (``..``, absolute, a drive).

    A zip batch's unpack stores it as the batch's error.
    """

    code = BatchErrorCode.ZIP_UNSAFE


class ZipTooLargeError(ConvertlyError):
    """A zip is too big to unpack (stored like `ZipUnsafeError`).

    Too many bytes or entries, or a bomb's compression ratio.
    """

    code = BatchErrorCode.ZIP_TOO_LARGE


class TargetSizeError(InvalidOptionsError):
    """The requested target size is below what the smallest encode reaches.

    Args:
        target: The requested size in bytes.
        smallest: The smallest size reached in bytes.

    Attributes:
        target: The requested size in bytes.
        smallest: The smallest size reached in bytes.
    """

    def __init__(self, target: int, smallest: int) -> None:
        message = (
            f"Cannot reach {human_size(target)}: the smallest WebP at quality 1 "
            f"is {human_size(smallest)}"
        )
        super().__init__(
            message, [{"loc": ("target_size",), "msg": message, "type": "target_size"}]
        )
        self.target = target
        self.smallest = smallest


# What each code means and what to do about it: `docs/error-codes.md` is generated from this
# (`python -m convertly_api.export_openapi`), and the API's `more_info` links to its anchors.
# A code of any enum above needs an entry; a test checks it.
ERROR_DOCS: dict[str, str] = {
    "invalid_request": "The request could not be read: a malformed body, a wrong content type or a "
    "parameter of the wrong shape. Fix the request; repeating it unchanged fails the same way.",
    "missing_field": "A required field or parameter is missing. `target` names it.",
    "invalid_field": "A field or parameter has a value that is not allowed. `target` names it and "
    "the message says what is accepted.",
    "digest_mismatch": "The upload's content does not match its `Content-Digest` header: the "
    "file changed or was cut off on the way. Upload it again.",
    "invalid_options": "The converter options are not valid for this converter. `target` names "
    "the option (`options.quality`); `GET /v1/converters/{name}` lists the options.",
    "unsupported": "No converter turns this source format into the requested target. "
    "`GET /v1/formats?source=...` lists the targets a format has.",
    "batch_not_supported": "A single conversion takes one target. For several targets or files, "
    "submit a batch (`POST /v1/batches`).",
    "batch_too_large": "The batch has more items or more bytes than `GET /v1/limits` allows "
    "(`max_batch_items`, `max_batch_bytes`). Split it.",
    "invalid_input": "The file is not what its format says, or it is damaged, so it cannot be "
    "read. Check the file; another target will not help.",
    "input_too_large": "The file, or the image inside it, is larger than this deployment accepts "
    "(`max_upload_size`, `max_input_size`, `max_image_pixels` in `GET /v1/limits`).",
    "storage_quota_exceeded": "The session's files would take more than its storage quota "
    "(`session_storage_quota` in `GET /v1/limits`; `GET /v1/session` shows what is used). "
    "Delete files you no longer need, or wait for them to expire.",
    "missing_tool": "The program this conversion needs is not installed on any live worker, or "
    "no live worker can run the converter. `GET /v1/converters` shows which are available.",
    "timeout": "The conversion took longer than `conversion_timeout_seconds`, or waited in the "
    "queue longer than `queue_timeout_seconds` (`GET /v1/limits`). A smaller input or simpler "
    "options may finish in time.",
    "output_exists": "The output already exists and may not be replaced (the CLI without "
    "`--overwrite`).",
    "conversion_failed": "The converter failed on this input. The message says why; retrying "
    "the same input usually fails again.",
    "session_expired": "The session credential is forged, expired or unknown. The cookie is "
    "cleared; the next request starts a new session. Files of the old session are not reachable.",
    "csrf_header_missing": "A state-changing request authenticated by the session cookie needs "
    "a non-empty `X-Requested-With` header. Send it (any value), or use a bearer token.",
    "not_found": "Nothing with this id exists for this session: it never existed, expired, or "
    "belongs to another session.",
    "method_not_allowed": "The path exists but not with this HTTP method.",
    "file_in_use": "A queued or running conversion still reads this file, so it cannot be "
    "deleted now. Cancel the conversion or wait for it to finish.",
    "idempotency_key_reused": "This `Idempotency-Key` was used before with a different request "
    "body. Use a new key for a new request.",
    "request_in_progress": "A request with this `Idempotency-Key` is still being handled. Retry "
    "after `Retry-After` seconds to get its answer.",
    "result_not_ready": "The conversion has not finished, so there is no result to download yet. "
    "Follow its events or poll it.",
    "batch_not_finished": "The batch still has items queued or running, so its archive is not "
    "ready. Wait for the batch's `done` event.",
    "rate_limited": "Too many requests in a short time. Wait `Retry-After` seconds; the "
    "`X-RateLimit-*` headers show the limit and when it resets.",
    "active_conversions_limit": "The session already has as many queued or running conversions "
    "as `max_active_conversions` allows. Wait for one to finish, or submit a batch (its extra "
    "items wait instead of failing).",
    "open_batches_limit": "The session already has as many unfinished batches as "
    "`max_open_batches` allows. Wait for one to finish or cancel one.",
    "service_unavailable": "A service this request needs (Redis, a worker) does not answer. "
    "Retry after `Retry-After` seconds; `GET /v1/ready` lists what is wrong.",
    "storage_full": "The storage volume is almost full, so new files are refused for now. "
    "Retry later.",
    "storage_unavailable": "The storage volume could not be read or written. Retry later.",
    "internal_error": "Something went wrong on the server. The `trace` (the request id) "
    "identifies the request in the server's logs; report it with the time.",
    "zip_unsafe": "The zip has an entry that escapes its folder, a link, or another trick "
    "that makes it unsafe to unpack. Nothing from it was used.",
    "zip_too_large": "The zip unpacks to more than `max_zip_uncompressed_size`, or compresses "
    "more than `max_zip_ratio` (`GET /v1/limits`): it looks like a zip bomb.",
    "unpack_lost": "The worker unpacking this zip stopped before it finished, too many times. "
    "Submit the batch again.",
    "skipped": "This zip entry was left out: it has no file name, is a symbolic link, or is "
    "encrypted. The message says which.",
    "unknown_format": "This zip entry's format could not be told, so it was left out.",
}
