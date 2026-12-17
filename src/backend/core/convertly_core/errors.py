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
    PASSWORD_REQUIRED = "password_required"  # noqa: S105 - a public error code
    WRONG_PASSWORD = "wrong_password"  # noqa: S105 - a public error code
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
    """The input exceeds a configured limit (bytes, pixels, pages)."""

    code = ErrorCode.INPUT_TOO_LARGE


class PasswordRequired(ConvertlyError):  # noqa: N818 - public name
    """The input needs a password."""

    code = ErrorCode.PASSWORD_REQUIRED


class WrongPassword(ConvertlyError):  # noqa: N818 - public name
    """The supplied password could not open the input."""

    code = ErrorCode.WRONG_PASSWORD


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
