"""CairoSVG entry point run in a separate process under the tool limits."""

import sys
from pathlib import Path
from typing import cast, override
from xml.etree.ElementTree import ParseError

from cairosvg.surface import PDFSurface, PNGSurface

from convertly_core.converters.svg import INVALID_SVG, TOO_MANY_PIXELS, SvgConverter


def render(src: Path, out: Path, max_pixels: int, options: SvgConverter) -> None:
    class LimitedPNGSurface(PNGSurface):
        # CairoSVG has resolved units, viewBox and scale here, before allocating pixels.
        @override
        def _create_surface(self, width: float, height: float) -> tuple[object, int, int]:
            if round(width) * round(height) > max_pixels:
                raise SystemExit(TOO_MANY_PIXELS)
            return cast("tuple[object, int, int]", super()._create_surface(width, height))

    surface = PDFSurface if out.suffix == ".pdf" else LimitedPNGSurface
    try:
        # Safe mode permits only data URLs and internal references.
        surface.convert(
            bytestring=src.read_bytes(),
            write_to=str(out),
            unsafe=False,
            output_width=options.width,
            output_height=options.height,
            scale=options.scale,
            background_color=options.background,
        )
    except ParseError, ValueError, OverflowError, RecursionError:
        raise SystemExit(INVALID_SVG) from None


if __name__ == "__main__":
    src, out, pixels, options = sys.argv[1:]
    render(Path(src), Path(out), int(pixels), SvgConverter.model_validate_json(options))
