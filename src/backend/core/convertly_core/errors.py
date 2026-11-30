"""Error family. Each error has a stable `code`; the CLI and API map codes to exit/HTTP status."""

from typing import Any, ClassVar


class ConvertlyError(Exception):
    """Base of every error the core raises.

    Attributes:
        code: Stable machine-readable code; the CLI and API map it to an exit/HTTP status.
    """

    code: ClassVar[str] = "error"


class UnsupportedConversion(ConvertlyError):
    """No converter handles this source/target pair, or the format is unknown."""

    code = "unsupported"


class InvalidOptions(ConvertlyError):
    """Converter options failed validation.

    Args:
        message: The error message.
        errors: Field locations and messages. Never contains the input values.

    Attributes:
        errors: Field locations and messages, as given.
    """

    code = "invalid_options"

    def __init__(self, message: str, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.errors = errors


class InvalidInput(ConvertlyError):
    """The input file is missing, empty, unrecognised or corrupt."""

    code = "invalid_input"


class InputTooLarge(ConvertlyError):
    """The input exceeds a configured limit (bytes, pixels)."""

    code = "input_too_large"


class OutputExists(ConvertlyError):
    """The output file exists and overwriting was not requested."""

    code = "output_exists"


class MissingTool(ConvertlyError):
    """A Python module the converter needs is not installed."""

    code = "missing_tool"


class ConversionFailed(ConvertlyError):
    """The converter crashed or produced no output."""

    code = "conversion_failed"
