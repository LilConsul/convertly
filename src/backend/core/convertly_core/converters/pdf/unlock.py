"""Write an unencrypted copy of a PDF."""

from typing import TYPE_CHECKING, override

from convertly_core.converters.pdf.base import PdfConverter
from convertly_core.errors import ConversionFailedError
from convertly_core.framework import register
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from pathlib import Path


@register
class PdfUnlockConverter(PdfConverter):
    """Create a copy of the input PDF without encryption or permissions restrictions."""

    name = "pdf_unlock"
    label = "Unlock PDF"
    targets = frozenset({"pdf"})
    allow_same_format = True

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        from pikepdf import PdfError

        out = work_dir / f"out.{target}"
        with self.open_pdf(src) as pdf:
            self.report_progress(0.5, "save")
            try:
                pdf.save(out, encryption=False)
            except PdfError, OSError:
                raise ConversionFailedError("Cannot write the unlocked PDF.") from None
        return ConverterOutput(files=[out])
