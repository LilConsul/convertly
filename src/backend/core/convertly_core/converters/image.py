"""Raster image conversion with Pillow (WebP output belongs to the WebP optimizer)."""

from typing import TYPE_CHECKING, Any, ClassVar, override

from pydantic import MISSING, Field

from convertly_core.converters.raster import ImageInfo, RasterConverter, colour_space, fit_mode
from convertly_core.framework import register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Quality, only_for
from convertly_core.framework.requirements import PILLOW

if TYPE_CHECKING:
    from pathlib import Path

PIL_NAMES = {
    "png": "PNG",
    "jpg": "JPEG",
    "gif": "GIF",
    "bmp": "BMP",
    "tiff": "TIFF",
    "avif": "AVIF",
    "ico": "ICO",
    "tga": "TGA",
    "pbm": "PPM",
    "pgm": "PPM",
    "ppm": "PPM",
    "jp2": "JPEG2000",
    "j2k": "JPEG2000",
    "pcx": "PCX",
    "qoi": "QOI",
}
_ANIMATED_TARGETS = {"gif", "tiff"}
_METADATA_TARGETS = {"png", "jpg", "tiff", "avif", "heic"}
_JPEG_MODES = {"RGB", "L", "CMYK"}
_ICO_MAX_SIZE = 256
QUALITY_TARGETS = ("jpg", "avif")


@register
class ImageConverter(RasterConverter):
    """Convert between raster formats with Pillow.

    Applies EXIF orientation, keeps animation for gif/tiff output (other targets get the
    first frame), flattens transparency onto white for JPEG, and strips metadata unless
    asked not to.
    """

    name = "image"
    sources = frozenset(PIL_NAMES) | {"webp", "psd", "dds"}
    targets = frozenset(PIL_NAMES)
    requires = (PILLOW,)
    pillow_formats: ClassVar[dict[str, str]] = PIL_NAMES

    quality: Quality | MISSING = Field(MISSING, json_schema_extra=only_for(*QUALITY_TARGETS))
    """Encoding quality for JPEG and AVIF."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        frames, info, source_mode = self._read(src, all_frames=target in _ANIMATED_TARGETS)

        self.report_progress(0.5, "encode")
        frames = [self._prepare(f, target) for f in frames]
        # The colour profile is colour data, not metadata: keep it, unless the pixels moved
        # to another colour space (CMYK -> RGB, colour -> gray), where it would be wrong.
        if colour_space(frames[0].mode) != colour_space(source_mode):
            info.pop("icc_profile", None)
        for f in frames:
            f.info.pop("icc_profile", None)  # passed explicitly; stop Pillow re-adding it
            if self.strip_metadata:
                for key in ("comment", "exif", "xmp", "id_section"):
                    f.info.pop(key, None)  # some encoders copy these from a frame automatically
        out = work_dir / f"{src.stem}.{target}"
        frames[0].save(
            out, format=self.pillow_formats[target], **self._save_kwargs(target, info, frames)
        )
        return ConverterOutput(files=[out])

    def _prepare(self, frame: Any, target: str) -> Any:
        from PIL import Image, ImageOps

        frame = fit_mode(self._resized(frame), target)
        if target == "ico":
            # Pillow writes its standard sizes from this square, without stretching the image.
            side = min(max(frame.size), _ICO_MAX_SIZE)
            if self.resize is not None:
                side = min(side, *self.resize)
            return ImageOps.pad(frame, (side, side), color=(0, 0, 0, 0))
        if target == "jpg" and frame.mode not in _JPEG_MODES:
            rgba = frame.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            frame = background
        return frame

    def _save_kwargs(self, target: str, info: ImageInfo, frames: list[Any]) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if len(frames) > 1:
            kwargs |= {"save_all": True, "append_images": frames[1:]}
            durations = info.get("durations") or []
            if any(d is not None for d in durations):  # per frame: keep uneven timing
                kwargs["duration"] = durations
            if "loop" in info:  # no loop extension means "play once": keep it that way
                kwargs["loop"] = info["loop"]
        if self.quality is not MISSING:
            kwargs["quality"] = self.quality
        if target in _METADATA_TARGETS:
            if info.get("icc_profile"):
                kwargs["icc_profile"] = info["icc_profile"]
            if not self.strip_metadata and info.get("exif"):
                kwargs["exif"] = info["exif"]
        return kwargs
