"""Render SVG with CairoSVG, keeping vector paths in PDF output."""

import gzip
import sys
import zlib
from typing import TYPE_CHECKING, Self, override

from pydantic import Field, PositiveInt, model_validator

from convertly_core.core_settings import core_settings
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.formats.detection import decode_text
from convertly_core.formats.image import Svg
from convertly_core.framework import Converter, register, run_tool
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.requirements import CAIROSVG, NUMPY, PILLOW

if TYPE_CHECKING:
    from pathlib import Path


INVALID_SVG = 10
TOO_MANY_PIXELS = 11


def _expand_svgz(src: Path, work_dir: Path) -> Path:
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
    expanded = work_dir / "input.svg"
    expanded.write_bytes(data)
    return expanded


@register
class SvgConverter(Converter):
    """Render SVG or SVGZ to an image or vector PDF. External resources are ignored."""

    name = "svg"
    label = "SVG"
    sources = frozenset({"svg", "svgz"})
    targets = frozenset({"png", "jpg", "webp", "pdf"})
    requires = (CAIROSVG, PILLOW, NUMPY)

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
        if source == "svgz":
            src = _expand_svgz(src, work_dir)
        self.report_progress(0.1, "render")
        out = work_dir / f"out.{target}"
        rendered = out if target == "pdf" else work_dir / "out.png"
        options = self
        if target == "jpg" and self.background is None:
            options = self.model_copy(update={"background": "white"})
        result = run_tool(
            [
                sys.executable,
                "-m",
                "convertly_core.converters.svg_render",
                src.absolute(),
                rendered.name,
                str(core_settings.max_image_pixels),
                options.model_dump_json(),
            ],
            cwd=work_dir,
            ok_codes=(0, INVALID_SVG, TOO_MANY_PIXELS),
        )
        if result.returncode == INVALID_SVG:
            raise InvalidInputError("Cannot render this SVG")
        if result.returncode == TOO_MANY_PIXELS:
            raise InputTooLargeError("Rendered SVG has too many pixels")
        if target in {"jpg", "webp"}:
            from PIL import Image

            self.report_progress(0.5, "encode")
            with Image.open(rendered) as frame:
                if target == "webp":
                    from convertly_core.optimize.webp import encode_still

                    out.write_bytes(encode_still(frame))
                else:
                    frame.convert("RGB").save(out, "JPEG")
        return ConverterOutput(files=[out])
