"""Write an unencrypted copy of a PDF."""

import warnings
from contextlib import contextmanager
from typing import TYPE_CHECKING, override

from convertly_core.converters.pdf.base import PdfConverter
from convertly_core.errors import ConversionFailedError, InvalidInputError
from convertly_core.framework import Module, register
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from pikepdf import Pdf


@register
class PdfUnlockConverter(PdfConverter):
    """Create a copy of the input PDF without encryption or permissions restrictions."""

    name = "pdf_unlock"
    label = "Unlock PDF"
    targets = frozenset({"pdf"})
    requires = (Module("pikepdf", extra="pdf"),)

    @contextmanager
    def open_pdf(self, src: Path) -> Generator[Pdf]:
        """Open the input for reading and close it when the caller finishes."""
        from pikepdf import PasswordError, Pdf, PdfError

        try:
            with warnings.catch_warnings():
                # Fine here: the password may be for other files of a batch.
                warnings.filterwarnings("ignore", "A password was provided", UserWarning)
                pdf = Pdf.open(src, password=self._password_value())
        except PasswordError:
            error = self._password_error()
        except PdfError, OSError, UnicodeError:
            error = InvalidInputError("Cannot read this PDF.")
        else:
            with pdf:
                yield pdf
            return
        # Library errors stay out of public errors and tracebacks.
        raise error

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        from pikepdf import PdfError

        out = work_dir / f"out.{target}"
        with self.open_pdf(src) as pdf:
            self.report_progress(0.5, "save")
            try:
                pdf.save(out, encryption=False)
            except PdfError, OSError:
                raise ConversionFailedError("Cannot write the unlocked PDF.") from None
        return ConverterOutput(files=[out])
