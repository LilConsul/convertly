"""Raster image conversion with Pillow (WebP output belongs to the WebP optimizer)."""

import warnings
from pathlib import Path
from typing import Any, override

from pydantic import MISSING, ValidationInfo, field_validator

from convertly_core.errors import InputTooLarge, InvalidInput
from convertly_core.framework import Converter, Module, register
from convertly_core.models import ConverterOutput
from convertly_core.options import Quality, Resizable
from convertly_core.settings import get_settings

PIL_NAMES = {"png": "PNG", "jpg": "JPEG", "gif": "GIF", "bmp": "BMP", "tiff": "TIFF"}
_ANIMATED_TARGETS = {"gif", "tiff"}
_METADATA_TARGETS = {"png", "jpg", "tiff"}
_JPEG_MODES = {"RGB", "L", "CMYK"}

# Pillow's `Image.info`: mostly string keys, but some plugins use (int, int) tuples.
type ImageInfo = dict[str | tuple[int, int], Any]


@register
class ImageConverter(Converter, Resizable):
    """Convert between raster formats with Pillow.

    Applies EXIF orientation, keeps animation for gif/tiff output (other targets get the
    first frame), flattens transparency onto white for JPEG, and strips metadata unless
    asked not to. WebP output belongs to the WebP optimizer, not here.
    """

    name = "image"
    sources = frozenset({"png", "jpg", "gif", "bmp", "tiff", "webp"})
    targets = frozenset({"png", "jpg", "gif", "bmp", "tiff"})
    requires = (Module("PIL", extra="image", package="Pillow"),)

    quality: Quality | MISSING = MISSING
    """JPEG quality (1-100). Only for jpg output."""
    strip_metadata: bool = True
    """Remove EXIF and ICC metadata."""

    @field_validator("quality")
    @classmethod
    def _quality_only_for_jpg(cls, v: Any, info: ValidationInfo) -> Any:
        target = (info.context or {}).get("target")  # no context: built directly, skip
        if v is not MISSING and target is not None and target != "jpg":
            raise ValueError("quality only applies to jpg output")
        return v

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        from PIL import Image, ImageOps, ImageSequence

        Image.MAX_IMAGE_PIXELS = get_settings().max_image_pixels
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                im = Image.open(src)
                im.load()
            except Image.DecompressionBombWarning, Image.DecompressionBombError:
                raise InputTooLarge(t"{src.name} has too many pixels") from None
            except OSError, SyntaxError:
                raise InvalidInput(t"{src.name} is not a readable image") from None

        with im:
            info = dict(im.info)
            keep_frames = target in _ANIMATED_TARGETS and getattr(im, "n_frames", 1) > 1
            frames = [f.copy() for f in ImageSequence.Iterator(im)] if keep_frames else [im.copy()]

        frames = [ImageOps.exif_transpose(f) for f in frames]
        # exif_transpose drops the orientation tag, so keep the EXIF of the upright image.
        info["exif"] = frames[0].info.get("exif") or info.get("exif")
        frames = [self._prepare(f, target) for f in frames]
        out = work_dir / f"{src.stem}.{target}"
        frames[0].save(out, format=PIL_NAMES[target], **self._save_kwargs(target, info, frames))
        return ConverterOutput(files=[out])

    def _prepare(self, frame: Any, target: str) -> Any:
        from PIL import Image

        if self.resize is not None:
            frame.thumbnail(self.resize)
        frame = _fit_mode(frame, target)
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
            if "duration" in info:
                kwargs["duration"] = info["duration"]
            kwargs["loop"] = info.get("loop", 0)
        if self.quality is not MISSING:
            kwargs["quality"] = self.quality
        if not self.strip_metadata and target in _METADATA_TARGETS:
            for key in ("exif", "icc_profile"):
                if info.get(key):
                    kwargs[key] = info[key]
        return kwargs


def _fit_mode(frame: Any, target: str) -> Any:
    """Convert `frame` to a pixel mode the target format can store, without losing tone.

    TIFF stores every mode. PNG keeps 16-bit gray. Other high-depth images (16/32-bit
    integer, float) are scaled down to 8-bit gray rather than clipped to white. CMYK
    becomes RGB except for JPEG. BMP has no gray+alpha, so LA/PA become RGBA.
    """
    mode = frame.mode
    if target == "tiff" or (target == "png" and mode.startswith("I;16")):
        return frame
    if mode in ("I", "F") or mode.startswith("I;16"):
        frame = _to_8bit(frame)
    elif mode == "CMYK" and target != "jpg":
        frame = frame.convert("RGB")
    elif target == "bmp" and mode in ("LA", "PA"):
        frame = frame.convert("RGBA")
    return frame


def _to_8bit(frame: Any) -> Any:
    wide = frame.convert("I") if frame.mode.startswith("I;16") else frame
    _, high = wide.getextrema()
    scale = 1 / 256 if high > 255 else 1  # 16-bit range -> 8-bit; already-small values stay
    return wide.point(lambda v: v * scale).convert("L")
