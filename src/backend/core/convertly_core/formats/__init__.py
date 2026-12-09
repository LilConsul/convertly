"""File formats. Each format is a class that registers itself; detection asks each in turn.

To add a format, define a `Format` (or `TextFormat`) subclass in the family module where it
belongs, or in a new module imported below.
"""

from convertly_core.formats import document, image, media, text  # noqa: F401  (registers)
from convertly_core.formats.base import FORMATS, Category, Format, TextFormat, normalize_format
from convertly_core.formats.detection import detect_format

__all__ = ["FORMATS", "Category", "Format", "TextFormat", "detect_format", "normalize_format"]
