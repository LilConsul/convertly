"""Error family. Each error has a stable `code`; the CLI and API map codes to exit/HTTP status."""

from typing import ClassVar, TypedDict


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
    """No converter handles this source/target pair, or the format is unknown."""

    code = "unsupported"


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
