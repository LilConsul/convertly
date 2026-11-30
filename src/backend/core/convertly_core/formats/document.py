"""Document formats: PDF and ZIP-based office documents."""

import zipfile
from pathlib import Path

from convertly_core.formats.base import Format


class Pdf(Format):
    extensions = (".pdf",)
    mime = "application/pdf"
    magic = (b"%PDF-",)


class ZipFormat(Format, abstract=True):
    """A ZIP container identified by what is inside it. Checked after strict signatures."""

    priority = 1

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
        """True if the archive's members mark it as this format."""
        raise NotImplementedError


class Docx(ZipFormat):
    extensions = (".docx",)
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "word/document.xml" in z.namelist()


class Xlsx(ZipFormat):
    extensions = (".xlsx",)
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "xl/workbook.xml" in z.namelist()


class Odt(ZipFormat):
    extensions = (".odt",)
    mime = "application/vnd.oasis.opendocument.text"

    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        if "mimetype" not in z.namelist():
            return False
        return z.read("mimetype").decode(errors="replace") == cls.mime
