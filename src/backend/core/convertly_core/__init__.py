"""Convertly core: the conversion engine shared by the CLI, API and worker.

Public API lives here. Each name is imported on first use (PEP 562), so a light submodule such as
`convertly_core.formats` never pulls in the engine; heavy conversion libraries load only when a
conversion runs.
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
        PasswordRequired,
        ToolTimeoutError,
        UnsupportedConversionError,
        WrongPassword,
    )
    from convertly_core.framework import Converter, register, run_tool
    from convertly_core.framework.models import ConversionResult, ConverterOutput
    from convertly_core.framework.options import Resizable
    from convertly_core.framework.progress import Progress, ProgressCallback

__version__ = "0.3.0"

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
    "PasswordRequired",
    "Progress",
    "ProgressCallback",
    "Resizable",
    "ToolTimeoutError",
    "UnsupportedConversionError",
    "WrongPassword",
    "__version__",
    "convert",
    "plan_conversion",
    "register",
    "run_job",
    "run_tool",
    "validate_conversion",
]

# Public name -> the module it is imported from on first use.
_LAZY: dict[str, str] = {
    "CheckedConversion": "convertly_core.engine.conversion",
    "ConversionCancelledError": "convertly_core.errors",
    "ConversionFailedError": "convertly_core.errors",
    "ConversionPlan": "convertly_core.engine.conversion",
    "ConversionResult": "convertly_core.framework.models",
    "Converter": "convertly_core.framework",
    "ConverterOutput": "convertly_core.framework.models",
    "ConvertlyError": "convertly_core.errors",
    "InputTooLargeError": "convertly_core.errors",
    "InvalidInputError": "convertly_core.errors",
    "InvalidOptionsError": "convertly_core.errors",
    "JOB_SCHEMA_VERSION": "convertly_core.engine.jobs",
    "Job": "convertly_core.engine.jobs",
    "MissingToolError": "convertly_core.errors",
    "OutputExistsError": "convertly_core.errors",
    "PasswordRequired": "convertly_core.errors",
    "Progress": "convertly_core.framework.progress",
    "ProgressCallback": "convertly_core.framework.progress",
    "Resizable": "convertly_core.framework.options",
    "ToolTimeoutError": "convertly_core.errors",
    "UnsupportedConversionError": "convertly_core.errors",
    "WrongPassword": "convertly_core.errors",
    "convert": "convertly_core.engine.conversion",
    "plan_conversion": "convertly_core.engine.conversion",
    "register": "convertly_core.framework",
    "run_job": "convertly_core.engine.jobs",
    "run_tool": "convertly_core.framework",
    "validate_conversion": "convertly_core.engine.conversion",
}


def __getattr__(name: str) -> object:
    """Import a public name on first use and keep it, so later lookups are plain attributes."""
    module = _LAZY.get(name)
    if module is None:
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_LAZY})
