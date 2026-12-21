"""File formats. Each format is a class that registers itself; detection asks each in turn.

To add a format, define a `Format` (or `TextFormat`) subclass in the family module where it
belongs, or in a new module imported below.
"""

from convertly_core.formats import archive, audio, data, document, font, image, text, video  # noqa: F401  (registers)
from convertly_core.formats.base import (
    CATEGORIES,
    CATEGORY_LABELS,
    FORMATS,
    ArchiveFormat,
    AudioFormat,
    DocumentFormat,
    Format,
    ImageFormat,
    TextFormat,
    VideoFormat,
    normalize_format,
)
from convertly_core.formats.data import DataFormat
from convertly_core.formats.detection import detect_format
from convertly_core.formats.font import FontFormat

__all__ = [
    "CATEGORIES",
    "CATEGORY_LABELS",
    "FORMATS",
    "ArchiveFormat",
    "AudioFormat",
    "DataFormat",
    "DocumentFormat",
    "FontFormat",
    "Format",
    "ImageFormat",
    "TextFormat",
    "VideoFormat",
    "detect_format",
    "normalize_format",
]
