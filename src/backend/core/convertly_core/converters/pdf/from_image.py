"""One raster image (its first frame) per PDF."""

from io import BytesIO
from typing import TYPE_CHECKING, Literal, Self, override

from pydantic import Field, model_validator

from convertly_core.converters.image import ImageConverter
from convertly_core.converters.raster import fit_mode, open_image
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import choice_labels
from convertly_core.framework.requirements import PILLOW

if TYPE_CHECKING:
    from pathlib import Path

_PASSTHROUGH = {"JPEG", "JPEG2000"}
_PAGE_SIZES = {"a4": (210 * 72 / 25.4, 297 * 72 / 25.4), "letter": (612, 792)}


def _image_bytes(src: Path) -> bytes:
    """Pass JPEG streams through untouched. Normalize other first frames to lossless PNG."""
    from PIL import ImageOps

    with open_image(src, passthrough=_PASSTHROUGH) as image:
        if image.format in _PASSTHROUGH:
            return src.read_bytes()
        frame = fit_mode(ImageOps.exif_transpose(image), "png")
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
        layout = img2pdf.get_layout_fun(
            pagesize=_PAGE_SIZES.get(self.page_size), border=(self.margin, self.margin)
        )
        out = work_dir / f"out.{target}"
        with out.open("wb") as stream:
            img2pdf.convert(data, layout_fun=layout, outputstream=stream)
        return ConverterOutput(files=[out])
