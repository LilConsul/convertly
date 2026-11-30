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
    code: ClassVar[str] = "error"

    def __init__(self, message: Template | str) -> None:
        self.template = message
        super().__init__(str(self))

    def __str__(self) -> str:
        if isinstance(self.template, str):
            return self.template
        return "".join(p if isinstance(p, str) else _render(p) for p in self.template)

    @property
    def fields(self) -> dict[str, object]:
        if isinstance(self.template, str):
            return {}
        return {i.expression: _safe(i.value) for i in self.template.interpolations}


class UnsupportedConversion(ConvertlyError):
    code = "unsupported"


class InvalidOptions(ConvertlyError):
    code = "invalid_options"

    def __init__(self, message: Template | str, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        super().__init__(message)


class InvalidInput(ConvertlyError):
    code = "invalid_input"


class InputTooLarge(ConvertlyError):
    code = "input_too_large"


class OutputExists(ConvertlyError):
    code = "output_exists"


class PasswordRequired(ConvertlyError):
    code = "password_required"


class WrongPassword(ConvertlyError):
    code = "wrong_password"


class MissingTool(ConvertlyError):
    code = "missing_tool"


class ConversionFailed(ConvertlyError):
    code = "conversion_failed"
