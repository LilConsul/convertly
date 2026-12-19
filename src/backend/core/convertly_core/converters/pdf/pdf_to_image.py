"""Render selected PDF pages as raster images."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from math import ceil
from threading import Lock
from typing import TYPE_CHECKING, cast, override

from pydantic import PositiveInt  # noqa: TC002 - Pydantic reads the annotation

from convertly_core.converters.image import PIL_NAMES
from convertly_core.converters.pdf.base import PdfConverter
from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    ErrorDetail,
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
)
from convertly_core.framework import Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import PageRange  # noqa: TC001 - Pydantic reads the annotation
from convertly_core.framework.requirements import NUMPY, PILLOW

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Iterator, Sequence
    from pathlib import Path
    from typing import BinaryIO

    from PIL.Image import Image
    from pypdfium2 import PdfDocument

# PDFium forbids concurrent calls even on separate documents. Hold it only around PDFium
# calls, so encoding runs in parallel and a job waiting for it can still be cancelled.
_PDFIUM = Lock()

# The selected pages together may have this many times CONVERTLY_MAX_IMAGE_PIXELS: 500
# million by default, about 230 A4 pages at 150 DPI. The per-page limit alone does not bound
# the time and disk space a long PDF takes.
_TOTAL_PIXELS_FACTOR = 5


@register
class PdfToImageConverter(PdfConverter):
    """Render one image per page. Multiple pages produce a ZIP or one multi-page TIFF."""

    name = "pdf_to_image"
    label = "PDF to image"
    targets = frozenset({"png", "jpg", "webp", "tiff"})
    requires = (Module("pypdfium2", extra="pdf"), PILLOW, NUMPY)
    # The per-page WebP search is too heavy for the fast queue.
    queue = "slow"

    dpi: PositiveInt = 150
    """Rendering resolution in dots per inch."""
    pages: PageRange | None = None
    """One-based page numbers or ranges, such as 1-3,5. Defaults to all pages."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        from pypdfium2 import PdfiumError, raw

        try:
            with _document(src, self._password_value()) as doc:
                with _PDFIUM:
                    count = len(doc)
                pages = _selection(self.pages, count)
                self._check_pixels(doc, pages)
                frames = self._render(doc, pages)
                files = _encode(frames, target, work_dir, self.dpi, len(str(count)))
        except PdfiumError as exc:
            if exc.err_code == raw.FPDF_ERR_PASSWORD:
                error = self._password_error()
            else:
                error = InvalidInputError("Cannot render this PDF.")
        else:
            return ConverterOutput(files=files)
        raise error

    def _check_pixels(self, doc: PdfDocument, pages: Sequence[int]) -> None:
        """Fail before rendering when one page, or all of them together, has too many pixels."""
        scale = self.dpi / 72
        limit = core_settings.max_image_pixels
        total = 0
        for number in pages:
            with _PDFIUM:
                width, height = doc.get_page_size(number - 1)
            pixels = ceil(width * scale) * ceil(height * scale)
            if pixels > limit:
                raise InputTooLargeError(f"Page {number} has too many pixels at {self.dpi} DPI")
            total += pixels
            if total > limit * _TOTAL_PIXELS_FACTOR:
                raise InputTooLargeError(
                    f"The selected pages have too many pixels at {self.dpi} DPI; "
                    "select fewer pages or a lower DPI"
                )

    def _render(self, doc: PdfDocument, pages: Sequence[int]) -> Iterator[tuple[int, Image]]:
        scale = self.dpi / 72
        for index, number in enumerate(pages):
            self.report_progress(index / len(pages), "render")
            with (
                _PDFIUM,
                closing(doc[number - 1]) as page,
                closing(page.render(scale=scale)) as bitmap,
            ):
                frame = cast("Image", bitmap.to_pil()).convert("RGB")
            yield number, frame


@contextmanager
def _document(src: Path, password: str) -> Generator[PdfDocument]:
    from pypdfium2 import PdfDocument

    with _PDFIUM:
        doc = PdfDocument(src, password=password)
    try:
        yield doc
    finally:
        with _PDFIUM:
            doc.close()


def _selection(pages: PageRange | None, count: int) -> Sequence[int]:
    if not count:
        raise InvalidInputError("This PDF has no pages.")
    if pages is None:
        return range(1, count + 1)
    if any(end > count for _, end in pages):
        message = f"Page numbers must be between 1 and {count}."
        raise InvalidOptionsError(
            message, errors=[ErrorDetail(loc=("pages",), msg=message, type="value_error")]
        )
    return list(dict.fromkeys(n for start, end in pages for n in range(start, end + 1)))


def _write_tiff(frames: Iterable[tuple[int, Image]], stream: BinaryIO, dpi: int) -> None:
    from PIL.TiffImagePlugin import AppendingTiffWriter

    # Pillow's save_all materializes append_images before writing the first page.
    with AppendingTiffWriter(stream) as writer:
        for _, frame in frames:
            frame.save(writer, "TIFF", dpi=(dpi, dpi), compression="tiff_adobe_deflate")
            writer.newFrame()


def _encode(
    frames: Iterable[tuple[int, Image]], target: str, work_dir: Path, dpi: int, digits: int
) -> list[Path]:
    """Write the frames. Page numbers in file names are padded to `digits`, so they sort."""
    if target == "tiff":
        out = work_dir / "out.tiff"
        with out.open("w+b") as stream:
            _write_tiff(frames, stream, dpi)
        return [out]

    def save(item: tuple[int, Image]) -> Path:
        number, frame = item
        path = work_dir / f"page-{number:0{digits}}.{target}"
        if target == "webp":
            from convertly_core.optimize.webp import Animation, optimize

            best = optimize(
                Animation([frame]),
                mode="auto",
                min_ssim=core_settings.default_min_ssim,
                target_size=None,
            )
            path.write_bytes(best.data)
        else:
            frame.save(path, PIL_NAMES[target], dpi=(dpi, dpi))
        return path

    workers = min(2, os.process_cpu_count() or 1)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(save, frames, buffersize=workers))
