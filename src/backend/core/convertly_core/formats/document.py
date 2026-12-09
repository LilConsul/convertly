"""Document formats: PDF and ZIP-based office documents."""

import zipfile
from typing import TYPE_CHECKING, override

from convertly_core.formats.base import Category, Format

if TYPE_CHECKING:
    from pathlib import Path


class Pdf(Format):
    category = Category.DOCUMENT
    extensions = (".pdf",)
    mime = "application/pdf"
    magic = (b"%PDF-",)


class ZipFormat(Format, abstract=True):
    """A ZIP container identified by what is inside it. Checked after strict signatures."""

    priority = 1

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if not head.startswith(b"PK\x03\x04"):
            return False
        try:
            with zipfile.ZipFile(path) as z:
                return cls.contains(z)
        except zipfile.BadZipFile:
            return False

    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        """Tell whether the archive's members mark it as this format.

        Args:
            z: The open archive.

        Returns:
            True if the archive is in this format.
        """
        raise NotImplementedError


class Docx(ZipFormat):
    category = Category.DOCUMENT
    extensions = (".docx",)
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "word/document.xml" in z.namelist()


class Xlsx(ZipFormat):
    category = Category.DOCUMENT
    extensions = (".xlsx",)
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "xl/workbook.xml" in z.namelist()


class Odt(ZipFormat):
    category = Category.DOCUMENT
    extensions = (".odt",)
    mime = "application/vnd.oasis.opendocument.text"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        if "mimetype" not in z.namelist():
            return False
        return z.read("mimetype").decode(errors="replace") == cls.mime
