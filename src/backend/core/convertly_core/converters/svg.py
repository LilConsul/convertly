"""Render SVG with CairoSVG, keeping vector paths in PDF output."""

import gzip
import zlib
from io import BytesIO
from typing import TYPE_CHECKING, Self, cast, override
from xml.etree.ElementTree import ParseError

from pydantic import Field, PositiveInt, model_validator

from convertly_core.core_settings import core_settings
from convertly_core.errors import InputTooLargeError, InvalidInputError, MissingToolError
from convertly_core.formats.detection import decode_text
from convertly_core.formats.image import Svg
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.requirements import NUMPY, PILLOW

if TYPE_CHECKING:
    from pathlib import Path


def _read_svg(src: Path, source: str) -> bytes:
    if source == "svg":
        return src.read_bytes()

    # Bound expansion before CairoSVG can decompress the entire stream.
    limit = core_settings.max_input_size
    try:
        with gzip.open(src) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise InputTooLargeError("Decompressed SVG exceeds the input size limit")
        Svg.check_text(decode_text(data))
    except gzip.BadGzipFile, EOFError, zlib.error, ValueError:
        raise InvalidInputError("Invalid compressed SVG") from None
    return data


@register
class SvgConverter(Converter):
    """Render SVG or SVGZ to an image or vector PDF. External resources are ignored."""

    name = "svg"
    label = "SVG"
    sources = frozenset({"svg", "svgz"})
    targets = frozenset({"png", "jpg", "webp", "pdf"})
    requires = (Module("cairosvg", extra="svg", package="CairoSVG"), PILLOW, NUMPY)

    width: PositiveInt | None = None
    """Output width in pixels. Omit height to keep the aspect ratio."""
    height: PositiveInt | None = None
    """Output height in pixels. Omit width to keep the aspect ratio."""
    scale: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    """Scale factor instead of a width or height."""
    background: str | None = None
    """CSS background colour. Defaults to white for JPEG and transparent otherwise."""

    @model_validator(mode="after")
    def _size_or_scale(self) -> Self:
        if self.scale != 1 and (self.width is not None or self.height is not None):
            raise ValueError("Use scale or explicit dimensions, not both")
        return self

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        data = _read_svg(src, source)
        self.report_progress(0.1, "render")
        rendered = self._render(data, target)
        out = work_dir / f"out.{target}"
        if target in {"png", "pdf"}:
            out.write_bytes(rendered)
        else:
            from PIL import Image

            self.report_progress(0.5, "encode")
            with Image.open(BytesIO(rendered)) as frame:
                if target == "webp":
                    from convertly_core.optimize.webp import encode_still

                    out.write_bytes(encode_still(frame))
                else:
                    frame.convert("RGB").save(out, "JPEG")
        return ConverterOutput(files=[out])

    def _render(self, data: bytes, target: str) -> bytes:
        try:
            from cairosvg.surface import PDFSurface, PNGSurface
        except OSError as exc:
            raise MissingToolError("SVG rendering needs the native Cairo library") from exc

        class LimitedPNGSurface(PNGSurface):
            # CairoSVG has resolved units, viewBox and scale here, before allocating pixels.
            @override
            def _create_surface(self, width: float, height: float) -> tuple[object, int, int]:
                if round(width) * round(height) > core_settings.max_image_pixels:
                    raise InputTooLargeError("Rendered SVG has too many pixels")
                return cast("tuple[object, int, int]", super()._create_surface(width, height))

        surface = PDFSurface if target == "pdf" else LimitedPNGSurface
        background = self.background or ("white" if target == "jpg" else None)
        try:
            # Safe mode permits only data URLs and internal references.
            return cast(
                "bytes",
                surface.convert(
                    bytestring=data,
                    unsafe=False,
                    output_width=self.width,
                    output_height=self.height,
                    scale=self.scale,
                    background_color=background,
                ),
            )
        except ParseError, ValueError, OverflowError, RecursionError:
            raise InvalidInputError("Cannot render this SVG") from None
