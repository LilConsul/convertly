"""Document formats: PDF and ZIP-based office documents.

`zipfile` is imported only when a ZIP is checked: it costs ~60 ms on Windows, and tab completion
imports this module on every Tab.
"""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import DocumentFormat

if TYPE_CHECKING:
    import zipfile
    from pathlib import Path


class Pdf(DocumentFormat):
    extensions = (".pdf",)
    mime = "application/pdf"
    magic = (b"%PDF-",)


class ZipFormat(DocumentFormat, abstract=True):
    """A ZIP container identified by what is inside it. Checked after strict signatures."""

    priority = 1

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if not head.startswith(b"PK\x03\x04"):
            return False
        import zipfile  # see the module docstring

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
    extensions = (".docx",)
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "word/document.xml" in z.namelist()


class Pptx(ZipFormat):
    extensions = (".pptx",)
    mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "ppt/presentation.xml" in z.namelist()


class Xlsx(ZipFormat):
    extensions = (".xlsx",)
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        return "xl/workbook.xml" in z.namelist()


class MimeZipFormat(ZipFormat, abstract=True):
    """A ZIP container with a mimetype member."""

    @override
    @classmethod
    def contains(cls, z: zipfile.ZipFile) -> bool:
        expected = cls.mime.encode("ascii")
        try:
            info = z.getinfo("mimetype")
        except KeyError:
            return False
        if info.file_size != len(expected):
            return False
        with z.open(info) as member:
            return member.read(len(expected)) == expected


class Odt(MimeZipFormat):
    extensions = (".odt",)
    mime = "application/vnd.oasis.opendocument.text"


class Ods(MimeZipFormat):
    extensions = (".ods",)
    mime = "application/vnd.oasis.opendocument.spreadsheet"


class Epub(MimeZipFormat):
    extensions = (".epub",)
    mime = "application/epub+zip"


class Xls(DocumentFormat):
    extensions = (".xls",)
    mime = "application/vnd.ms-excel"
    magic = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if not head.startswith(cls.magic):
            return False
        from convertly_core.formats.ole import stream_names

        names = stream_names(path)
        if names is None:
            return False
        return bool({"Workbook", "Book"} & set(names))
