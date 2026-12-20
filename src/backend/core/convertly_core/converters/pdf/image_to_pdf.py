"""One raster image (its first frame) per PDF."""

import re
from io import BytesIO
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Self, override

from pydantic import Field, model_validator

from convertly_core.converters.image import ImageConverter
from convertly_core.converters.raster import colour_space, fit_mode, open_image
from convertly_core.errors import InvalidInputError
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import StripMetadata, choice_labels
from convertly_core.framework.requirements import PILLOW

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image

# Not JPEG 2000: img2pdf embeds only an sRGB or grey one, and Pillow cannot tell those from
# others (YCC, an ICC profile), so it becomes a lossless PNG like the other formats.
_PASSTHROUGH = {"JPEG", "MPO"}
# EXIF orientation -> the page rotation img2pdf applies. It cannot mirror (2, 4, 5, 7).
_PAGE_ROTATIONS = {1: "0", 3: "180", 6: "90", 8: "270"}
_PAGE_SIZES = {"a4": (210 * 72 / 25.4, 297 * 72 / 25.4), "letter": (612, 792)}
# A lower DPI is a placeholder, not a print size: Pillow reads 1 from a TIFF that has none.
_MIN_DPI = 10
_MIN_PAGE_SIZE = 3  # points per side; PDF's smallest page (ISO 32000-1, Annex C)

# JPEG markers (ITU-T T.81, B.1.1.3). APP segments hold metadata (EXIF, XMP, IPTC, the MPO
# index, thumbnails), except density (JFIF), the colour profile and Adobe's colour transform.
_EOI, _SOS, _COM = 0xD9, 0xDA, 0xFE
_APP = range(0xE0, 0xF0)
_KEPT_APP = (b"JFIF\0", b"ICC_PROFILE\0", b"Adobe")
_MARKER = re.compile(rb"\xff+([^\x00\xff])")  # 0xFF fill bytes may come before a marker
# Scan data ends at the first marker that is not a stuffed 0xFF (0x00) or a restart (RST0-7).
_SCAN_END = re.compile(rb"\xff+[^\x00\xd0-\xd7\xff]")


class _PageImage(NamedTuple):
    data: bytes
    rotation: str = "0"  # an img2pdf.Rotation name
    dpi: tuple[float, float] | None = None  # the source's, when `data` lost it


def _page_image(src: Path, *, strip: bool) -> _PageImage:
    """Copy a JPEG stream in when img2pdf can orient it, else make a PNG.

    Stripping copies the JPEG without its metadata segments.
    """
    from PIL.ExifTags import Base

    with open_image(src, passthrough=_PASSTHROUGH) as image:
        if image.format not in _PASSTHROUGH:
            return _PageImage(_upright_png(image))
        rotation = _PAGE_ROTATIONS.get(image.getexif().get(Base.Orientation, 1))
        if rotation is not None:
            if not strip:
                return _PageImage(src.read_bytes(), rotation)
            # The EXIF goes, and with it the DPI Pillow may have read from there.
            return _PageImage(_strip_jpeg(src.read_bytes()), rotation, image.info.get("dpi"))
    with open_image(src) as image:
        return _PageImage(_upright_png(image))


def _strip_jpeg(data: bytes) -> bytes:
    """The first JPEG image in `data`, with its compressed data unchanged and no metadata.

    Stops at the first end of image: an MPO keeps its first frame, and data appended after
    the image (a motion photo's video) is left out.
    """
    out = bytearray(data[:2])  # start of image
    pos = 2
    while match := _MARKER.match(data, pos):
        marker, start, end = match[1][0], match.end() - 2, match.end()
        if marker == _EOI:
            out += data[start:end]
            break
        end += int.from_bytes(data[end : end + 2])  # the length counts itself, not the marker
        if marker == _SOS:
            scan_end = _SCAN_END.search(data, end)
            end = scan_end.start() if scan_end else len(data)
        segment = data[start:end]
        metadata = marker == _COM or (marker in _APP and not segment[4:].startswith(_KEPT_APP))
        if not metadata:
            out += segment
        pos = end
    return bytes(out)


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
class ImageToPdfConverter(Converter, StripMetadata):
    """Place the first frame on one PDF page, copying in a JPEG's compressed image data."""

    name = "image_to_pdf"
    label = "Image to PDF"
    sources = ImageConverter.sources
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
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        import img2pdf

        self.report_progress(0.1, "decode")
        image = _page_image(src, strip=self.strip_metadata)
        self.report_progress(0.5, "encode")
        place = img2pdf.get_layout_fun(
            pagesize=_PAGE_SIZES.get(self.page_size), border=(self.margin, self.margin)
        )

        def layout(width: int, height: int, dpi: tuple[float, float]) -> Any:
            dpi = image.dpi or dpi
            if min(dpi) < _MIN_DPI:
                dpi = (img2pdf.default_dpi, img2pdf.default_dpi)
            page = place(width, height, dpi)  # page width and height, then the image's
            if min(page[:2]) < _MIN_PAGE_SIZE:
                raise InvalidInputError(
                    f"{src.name} makes a page smaller than PDF allows; choose A4 or Letter"
                )
            return page

        out = work_dir / f"out.{target}"
        try:
            with out.open("wb") as stream:
                img2pdf.convert(
                    image.data,
                    layout_fun=layout,
                    rotation=img2pdf.Rotation[image.rotation],
                    first_frame_only=True,
                    outputstream=stream,
                )
        except (
            img2pdf.AlphaChannelError,
            img2pdf.ImageOpenError,
            img2pdf.JpegColorspaceError,
            img2pdf.NegativeDimensionError,
            img2pdf.PdfTooLargeError,
            img2pdf.UnsupportedColorspaceError,
        ):
            raise InvalidInputError(f"{src.name} cannot be placed in a PDF") from None
        return ConverterOutput(files=[out])
