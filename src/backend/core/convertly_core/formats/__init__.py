"""File formats: the catalog of known formats and content-based detection."""

from convertly_core.formats.catalog import FORMATS, Format, normalize_format
from convertly_core.formats.detection import detect_format

__all__ = ["FORMATS", "Format", "detect_format", "normalize_format"]
