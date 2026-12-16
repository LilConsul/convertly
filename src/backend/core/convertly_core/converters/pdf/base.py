"""Shared PDF opening and validation."""

from contextlib import contextmanager
from typing import TYPE_CHECKING

from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    InputTooLargeError,
    InvalidInputError,
    PasswordRequired,
    WrongPassword,
)
from convertly_core.framework.converter import Converter
from convertly_core.framework.options import Password
from convertly_core.framework.requirements import Module

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from pikepdf import Pdf


class PdfConverter(Converter):
    """Base for converters that read PDFs."""

    sources = frozenset({"pdf"})
    requires = (Module("pikepdf", extra="pdf"),)

    password: Password | None = None
    """Password for opening an encrypted PDF. Leave blank if the PDF opens without one."""

    @contextmanager
    def open_pdf(self, src: Path) -> Generator[Pdf]:
        """Open the input for reading and close it when the caller finishes."""
        from pikepdf import PasswordError, Pdf, PdfError

        password = "" if self.password is None else self.password.get_secret_value()
        try:
            pdf = Pdf.open(src, password=password)
        except PasswordError:
            if self.password is None:
                error = PasswordRequired("This PDF requires a password.")
            else:
                error = WrongPassword("The password could not open this PDF.")
        except PdfError, OSError, UnicodeError:
            error = InvalidInputError("Cannot read this PDF.")
        else:
            with pdf:
                try:
                    pages = len(pdf.pages)
                except PdfError:
                    raise InvalidInputError("Cannot read the pages of this PDF.") from None
                limit = core_settings.max_pdf_pages
                if pages > limit:
                    raise InputTooLargeError(f"This PDF has {pages} pages. The limit is {limit}.")
                yield pdf
            return
        # Library errors stay out of public errors and tracebacks.
        raise error
