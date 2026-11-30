"""Error family. Each error has a stable `code`; the CLI and API map codes to exit/HTTP status.

Messages are template strings (PEP 750). Any interpolated secret is rendered as `***`, so a
password can never reach `str(error)` or `error.fields`.
"""

from string.templatelib import Interpolation, Template
from typing import Any, ClassVar

from pydantic import Secret, SecretBytes, SecretStr

REDACTED = "***"
_SECRET_TYPES = (SecretStr, SecretBytes, Secret)


def _safe(value: object) -> object:
    return REDACTED if isinstance(value, _SECRET_TYPES) else value


def _render(part: Interpolation) -> str:
    value = _safe(part.value)
    match part.conversion:
        case "r":
            value = repr(value)
        case "s":
            value = str(value)
        case "a":
            value = ascii(value)
    return format(value, part.format_spec)


class ConvertlyError(Exception):
    """Base of every error the core raises.

    Example:
        ``raise WrongPassword(t"Cannot open {src.name}")``

    Args:
        message: A template string (preferred) or a plain string.

    Attributes:
        code: Stable machine-readable code; the CLI and API map it to an exit/HTTP status.
        template: The message as given.
    """

    code: ClassVar[str] = "error"

    def __init__(self, message: Template | str) -> None:
        self.template = message
        super().__init__(str(self))

    def __reduce__(self) -> tuple[Any, ...]:
        """Pickle as the redacted message, so secrets never cross a process boundary.

        Extra attributes (e.g. `InvalidOptions.errors`) travel too; `fields` is empty after.
        """
        extra = {k: v for k, v in self.__dict__.items() if k != "template"}
        return _restore, (type(self), str(self), extra)

    def __str__(self) -> str:
        if isinstance(self.template, str):
            return self.template
        return "".join(p if isinstance(p, str) else _render(p) for p in self.template)

    @property
    def fields(self) -> dict[str, object]:
        """Interpolated values by expression, for structured logs. Secrets are redacted."""
        if isinstance(self.template, str):
            return {}
        return {i.expression: _safe(i.value) for i in self.template.interpolations}


def _restore(cls: type[ConvertlyError], message: str, extra: dict[str, Any]) -> ConvertlyError:
    err = cls.__new__(cls)
    ConvertlyError.__init__(err, message)
    err.__dict__.update(extra)
    return err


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

    def __init__(self, message: Template | str, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        super().__init__(message)


class InvalidInput(ConvertlyError):
    """The input file is missing, empty, unrecognised or corrupt."""

    code = "invalid_input"


class InputTooLarge(ConvertlyError):
    """The input exceeds a configured limit (bytes, pixels, pages)."""

    code = "input_too_large"


class OutputExists(ConvertlyError):
    """The output file exists and overwriting was not requested."""

    code = "output_exists"


class PasswordRequired(ConvertlyError):
    """The input is encrypted and no password was given."""

    code = "password_required"


class WrongPassword(ConvertlyError):
    """The given password does not open the input."""

    code = "wrong_password"


class MissingTool(ConvertlyError):
    """A program or Python module the converter needs is not installed."""

    code = "missing_tool"


class ConversionFailed(ConvertlyError):
    """The converter crashed or produced no output."""

    code = "conversion_failed"
