"""Convertly core: the conversion engine shared by the CLI and API.

Public API lives here. Heavy conversion libraries are only imported when a conversion runs.
"""

from convertly_core.engine import convert
from convertly_core.errors import (
    ConversionFailedError,
    ConvertlyError,
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    MissingToolError,
    OutputExistsError,
    UnsupportedConversionError,
)
from convertly_core.framework import Converter, register
from convertly_core.models import ConversionResult, ConverterOutput
from convertly_core.options import Resizable

__version__ = "0.1.0"

__all__ = [
    "ConversionFailedError",
    "ConversionResult",
    "Converter",
    "ConverterOutput",
    "ConvertlyError",
    "InputTooLargeError",
    "InvalidInputError",
    "InvalidOptionsError",
    "MissingToolError",
    "OutputExistsError",
    "Resizable",
    "UnsupportedConversionError",
    "__version__",
    "convert",
    "register",
]
