"""Error family. Each error has a stable `code`; the CLI and API map codes to exit/HTTP status."""

from typing import ClassVar, TypedDict

from convertly_core.sizes import human_size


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

    code = "unsupported"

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

    code = "invalid_options"

    def __init__(self, message: str, errors: list[ErrorDetail]) -> None:
        super().__init__(message)
        self.errors = errors


class InvalidInputError(ConvertlyError):
    """The input file is missing, empty, unrecognised or corrupt."""

    code = "invalid_input"


class InputTooLargeError(ConvertlyError):
    """The input exceeds a configured limit (bytes, pixels)."""

    code = "input_too_large"


class OutputExistsError(ConvertlyError):
    """The output file exists and overwriting was not requested."""

    code = "output_exists"


class MissingToolError(ConvertlyError):
    """A Python module the converter needs is not installed."""

    code = "missing_tool"


class ConversionFailedError(ConvertlyError):
    """The converter crashed or produced no output."""

    code = "conversion_failed"


class ToolTimeoutError(ConvertlyError):
    """An external program ran longer than ``tool_timeout_seconds`` and was killed."""

    code = "timeout"


class ConversionCancelledError(ConvertlyError):
    """The conversion was cancelled while it ran; any external program was stopped."""

    code = "cancelled"


class ZipUnsafeError(ConvertlyError):
    """A zip entry's name would escape the folder it unpacks into (``..``, absolute, a drive).

    A zip batch's unpack stores it as the batch's error.
    """

    code = "zip_unsafe"


class ZipTooLargeError(ConvertlyError):
    """A zip is too big to unpack (stored like `ZipUnsafeError`).

    Too many bytes or entries, a bomb's compression ratio, or an entry holding more than it
    declared.
    """

    code = "zip_too_large"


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
