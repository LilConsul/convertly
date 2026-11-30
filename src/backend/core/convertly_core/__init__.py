"""Convertly core: the conversion engine shared by the CLI, API and worker.

Public API lives here. Heavy conversion libraries are only imported when a conversion runs.
"""

from typing import Any

from convertly_core.engine import convert, run_job
from convertly_core.errors import (
    ConversionFailed,
    ConvertlyError,
    InputTooLarge,
    InvalidInput,
    InvalidOptions,
    MissingTool,
    OutputExists,
    PasswordRequired,
    UnsupportedConversion,
    WrongPassword,
)
from convertly_core.framework import Converter, register
from convertly_core.models import ConversionResult, ConverterOutput, FidelityReport, WebpReport
from convertly_core.options import Resizable

__version__ = "0.1.0"

__all__ = [
    "ConversionFailed",
    "ConversionResult",
    "Converter",
    "ConverterOutput",
    "ConvertlyError",
    "FidelityReport",
    "InputTooLarge",
    "InvalidInput",
    "InvalidOptions",
    "Job",
    "MissingTool",
    "OutputExists",
    "PasswordRequired",
    "Resizable",
    "UnsupportedConversion",
    "WebpReport",
    "WrongPassword",
    "__version__",
    "convert",
    "register",
    "run_job",
]


def __getattr__(name: str) -> Any:
    if name == "Job":  # built lazily: its union covers every registered converter
        from convertly_core.models.jobs import job_model

        return job_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
