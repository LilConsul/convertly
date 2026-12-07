"""Convertly core: the conversion engine shared by the CLI, API and worker.

Public API lives here. Heavy conversion libraries are only imported when a conversion runs.
"""

from convertly_core.engine.conversion import (
    CheckedConversion,
    ConversionPlan,
    convert,
    plan_conversion,
    validate_conversion,
)
from convertly_core.engine.jobs import JOB_SCHEMA_VERSION, Job, run_job
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    ConvertlyError,
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    MissingToolError,
    OutputExistsError,
    ToolTimeoutError,
    UnsupportedConversionError,
)
from convertly_core.framework import Converter, register, run_tool
from convertly_core.framework.models import ConversionResult, ConverterOutput
from convertly_core.framework.options import Resizable
from convertly_core.framework.progress import Progress, ProgressCallback

__version__ = "0.1.0"

__all__ = [
    "JOB_SCHEMA_VERSION",
    "CheckedConversion",
    "ConversionCancelledError",
    "ConversionFailedError",
    "ConversionPlan",
    "ConversionResult",
    "Converter",
    "ConverterOutput",
    "ConvertlyError",
    "InputTooLargeError",
    "InvalidInputError",
    "InvalidOptionsError",
    "Job",
    "MissingToolError",
    "OutputExistsError",
    "Progress",
    "ProgressCallback",
    "Resizable",
    "ToolTimeoutError",
    "UnsupportedConversionError",
    "__version__",
    "convert",
    "plan_conversion",
    "register",
    "run_job",
    "run_tool",
    "validate_conversion",
]
