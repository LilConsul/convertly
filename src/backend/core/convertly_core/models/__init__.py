"""Data the core hands around: converter outputs, results, reports and queue jobs.

`jobs` is imported explicitly (`from convertly_core.models import jobs`) because its union
is built from the registry, which itself depends on `results`.
"""

from convertly_core.models.results import (
    ConversionResult,
    ConverterOutput,
    FidelityReport,
    Report,
    WebpReport,
)

__all__ = ["ConversionResult", "ConverterOutput", "FidelityReport", "Report", "WebpReport"]
