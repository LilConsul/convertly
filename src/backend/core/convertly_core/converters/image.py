"""Raster image conversion with Pillow (WebP output belongs to the WebP optimizer)."""

import warnings
from typing import TYPE_CHECKING, Any, override

from pydantic import MISSING, ValidationInfo, field_validator

from convertly_core.core_settings import get_settings
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Quality, Resizable

if TYPE_CHECKING:
    from pathlib import Path

_MAX_8BIT = 255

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
    """Remove EXIF metadata (camera, GPS). The colour profile is kept: it is colour data."""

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
        self.report_progress(0.1, "decode")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                im = Image.open(src)
                im.load()
            except Image.DecompressionBombWarning, Image.DecompressionBombError:
                raise InputTooLargeError(f"{src.name} has too many pixels") from None
            except OSError, SyntaxError:
                raise InvalidInputError(f"{src.name} is not a readable image") from None

        with im:
            info = dict(im.info)
            source_mode = im.mode
            keep_frames = target in _ANIMATED_TARGETS and getattr(im, "n_frames", 1) > 1
            frames = [f.copy() for f in ImageSequence.Iterator(im)] if keep_frames else [im.copy()]
        durations = [f.info.get("duration") for f in frames]

        self.report_progress(0.5, "encode")
        frames = [ImageOps.exif_transpose(f) for f in frames]
        # exif_transpose drops the orientation tag, so keep the EXIF of the upright image.
        info["exif"] = frames[0].info.get("exif") or info.get("exif")
        frames = [self._prepare(f, target) for f in frames]
        # The colour profile is colour data, not metadata: keep it, unless the pixels moved
        # to another colour space (CMYK -> RGB, colour -> gray), where it would be wrong.
        if _colour_space(frames[0].mode) != _colour_space(source_mode):
            info.pop("icc_profile", None)
        for f in frames:  # we pass it explicitly; stop Pillow from re-adding it on its own
            f.info.pop("icc_profile", None)
        info["durations"] = durations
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
            durations = info.get("durations") or []
            if any(d is not None for d in durations):  # per frame: keep uneven timing
                kwargs["duration"] = [d if d is not None else 100 for d in durations]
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
    scale = 1 / 256 if high > _MAX_8BIT else 1  # 16-bit range -> 8-bit; already-small values stay
    return wide.point(lambda v: v * scale).convert("L")


def _colour_space(mode: str) -> str:
    if mode in ("CMYK", "YCbCr", "LAB", "HSV"):
        return mode
    if mode in ("1", "L", "LA", "I", "F") or mode.startswith("I;16"):
        return "gray"
    return "rgb"  # RGB, RGBA, P, PA
