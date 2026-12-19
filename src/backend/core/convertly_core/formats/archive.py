"""Archive formats: zip and other container formats."""

from convertly_core.formats.base import ArchiveFormat


class Zip(ArchiveFormat):
    """A generic ZIP archive. Detected after the ZIP-based document formats (lower priority)."""

    extensions = (".zip",)
    mime = "application/zip"
    magic = (b"PK\x03\x04",)
    # Checked last: docx/xlsx/odt sniff returns True for a zip too; they run first (priority=1).
    priority = 0
    compressed = True
    label = "ZIP"
