"""One raster image (its first frame) per PDF."""

from io import BytesIO
from typing import TYPE_CHECKING, Any, Literal, Self, override

from pydantic import Field, model_validator

from convertly_core.converters.image import ImageConverter
from convertly_core.converters.raster import colour_space, fit_mode, open_image
from convertly_core.errors import InvalidInputError
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import choice_labels
from convertly_core.framework.requirements import PILLOW

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image

_PASSTHROUGH = {"JPEG", "JPEG2000", "MPO"}
# EXIF orientations img2pdf applies by rotating the page. It cannot mirror (2, 4, 5, 7).
_PAGE_ROTATIONS = {1, 3, 6, 8}
_PAGE_SIZES = {"a4": (210 * 72 / 25.4, 297 * 72 / 25.4), "letter": (612, 792)}
# A lower DPI is a placeholder, not a print size: Pillow reads 1 from a TIFF that has none.
_MIN_DPI = 10


def _image_bytes(src: Path) -> bytes:
    """Pass JPEG streams through untouched when img2pdf can orient them, else make a PNG."""
    from PIL.ExifTags import Base

    with open_image(src, passthrough=_PASSTHROUGH) as image:
        if image.format not in _PASSTHROUGH:
            return _upright_png(image)
        if image.getexif().get(Base.Orientation, 1) in _PAGE_ROTATIONS:
            return src.read_bytes()
    with open_image(src) as image:
        return _upright_png(image)


def _upright_png(image: Image) -> bytes:
    """The first frame, turned upright, as lossless PNG."""
    from PIL import ImageOps

    frame = fit_mode(ImageOps.exif_transpose(image), "png")
    # The colour profile would be wrong for pixels moved to another colour space (CMYK -> RGB).
    if colour_space(frame.mode) != colour_space(image.mode):
        frame.info.pop("icc_profile", None)
    buffer = BytesIO()
    frame.save(buffer, "PNG", dpi=image.info.get("dpi"))
    return buffer.getvalue()


@register
class ImageToPdfConverter(Converter):
    """Place the first frame on one PDF page, preserving the original JPEG stream."""

    name = "image_to_pdf"
    label = "Image to PDF"
    sources = ImageConverter.sources | {"jp2"}
    targets = frozenset({"pdf"})
    requires = (PILLOW, Module("img2pdf", extra="pdf"))

    page_size: Literal["fit", "a4", "letter"] = Field(
        default="fit", json_schema_extra=choice_labels({"a4": "A4"})
    )
    """Fit the page to the image or center it proportionally on A4 or Letter."""

    margin: float = Field(default=0, ge=0, allow_inf_nan=False)
    """Minimum margin on each side in PDF points (72 points per inch)."""

    @model_validator(mode="after")
    def _check_margin(self) -> Self:
        size = _PAGE_SIZES.get(self.page_size)
        if size and 2 * self.margin >= min(size):
            raise ValueError("Margins must leave room for the image")
        return self

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        import img2pdf

        self.report_progress(0.1, "decode")
        data = _image_bytes(src)
        self.report_progress(0.5, "encode")
        place = img2pdf.get_layout_fun(
            pagesize=_PAGE_SIZES.get(self.page_size), border=(self.margin, self.margin)
        )

        def layout(width: int, height: int, dpi: tuple[float, float]) -> Any:
            if min(dpi) < _MIN_DPI:
                dpi = (img2pdf.default_dpi, img2pdf.default_dpi)
            return place(width, height, dpi)

        out = work_dir / f"out.{target}"
        try:
            with out.open("wb") as stream:
                img2pdf.convert(data, layout_fun=layout, first_frame_only=True, outputstream=stream)
        except (
            img2pdf.AlphaChannelError,
            img2pdf.ExifOrientationError,
            img2pdf.ImageOpenError,
            img2pdf.JpegColorspaceError,
            img2pdf.NegativeDimensionError,
            img2pdf.PdfTooLargeError,
            img2pdf.UnsupportedColorspaceError,
        ):
            raise InvalidInputError(f"{src.name} cannot be placed in a PDF") from None
        return ConverterOutput(files=[out])
