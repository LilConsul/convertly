"""HEIC conversions through the optional Pillow plugin."""

from typing import TYPE_CHECKING, override

from pydantic import MISSING, Field

from convertly_core.converters.image import QUALITY_TARGETS, ImageConverter
from convertly_core.converters.pdf.image_to_pdf import ImageToPdfConverter
from convertly_core.converters.webp import WebpConverter
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.options import Quality, only_for

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_core.framework.models import ConverterOutput

_HEIC = frozenset({"heic"})
_HEIF = Module("pillow_heif", extra="heif", package="pillow-heif")


class _HeifPlugin(Converter):
    """Load the plugin when a conversion involving HEIC runs."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        from pillow_heif import register_heif_opener

        register_heif_opener(thumbnails=False)
        return super()._convert(src, source, target, work_dir)


@register
class HeicImageConverter(_HeifPlugin, ImageConverter):
    """Convert HEIC / HEIF to and from other raster image formats."""

    name = "heic_image"
    label = "HEIC image"
    sources = ImageConverter.sources | _HEIC
    targets = ImageConverter.targets | _HEIC
    skip_pairs = ImageConverter.pairs()
    requires = (*ImageConverter.requires, _HEIF)
    pillow_formats = ImageConverter.pillow_formats | {"heic": "HEIF"}

    quality: Quality | MISSING = Field(
        MISSING, json_schema_extra=only_for(*QUALITY_TARGETS, "heic")
    )
    """Encoding quality for JPEG, AVIF and HEIC."""


@register
class HeicToWebpConverter(_HeifPlugin, WebpConverter):
    """Convert HEIC / HEIF to an optimized WebP."""

    name = "heic_to_webp"
    label = "HEIC to WebP"
    sources = _HEIC
    requires = (*WebpConverter.requires, _HEIF)


@register
class HeicToPdfConverter(_HeifPlugin, ImageToPdfConverter):
    """Place the first frame of a HEIC / HEIF image on a PDF page."""

    name = "heic_to_pdf"
    label = "HEIC to PDF"
    sources = _HEIC
    requires = (*ImageToPdfConverter.requires, _HEIF)
