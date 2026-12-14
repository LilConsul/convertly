"""What the Pillow-based raster converters share: decoding, orientation, resizing, pixel modes."""

import warnings
from abc import ABC
from typing import TYPE_CHECKING, Any

from convertly_core.core_settings import core_settings
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.framework import Converter
from convertly_core.framework.options import Resizable

if TYPE_CHECKING:
    from pathlib import Path

_MAX_8BIT = 255

# Pillow's `Image.info`: mostly string keys, but some plugins use (int, int) tuples.
type ImageInfo = dict[str | tuple[int, int], Any]


class RasterConverter(Converter, Resizable, ABC):
    """Base of the converters that read raster images with Pillow. Not registered itself."""

    strip_metadata: bool = True
    """Remove EXIF metadata (camera, GPS). The colour profile is kept: it is colour data."""

    def _read(self, src: Path, *, all_frames: bool) -> tuple[list[Any], ImageInfo, str]:
        """Decode `src` into upright frames (all of them, or only the first).

        Returns:
            The frames, the image info (EXIF of the upright image, per-frame `durations`),
            and the source's pixel mode.

        Raises:
            InputTooLargeError: The image has too many pixels.
            InvalidInputError: The file is not a readable image.
        """
        from PIL import Image, ImageOps, ImageSequence

        Image.MAX_IMAGE_PIXELS = core_settings.max_image_pixels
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
            info["format"] = im.format
            source_mode = im.mode
            keep_frames = all_frames and getattr(im, "n_frames", 1) > 1
            frames = [f.copy() for f in ImageSequence.Iterator(im)] if keep_frames else [im.copy()]
        info["durations"] = [f.info.get("duration") for f in frames]

        frames = [ImageOps.exif_transpose(f) for f in frames]
        # exif_transpose drops the orientation tag, so keep the EXIF of the upright image.
        info["exif"] = frames[0].info.get("exif") or info.get("exif")
        return frames, info, source_mode

    def _resized(self, frame: Any) -> Any:
        if self.resize is not None:
            frame.thumbnail(self.resize)
        return frame


def fit_mode(frame: Any, target: str) -> Any:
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


def colour_space(mode: str) -> str:
    if mode in ("CMYK", "YCbCr", "LAB", "HSV"):
        return mode
    if mode in ("1", "L", "LA", "I", "F") or mode.startswith("I;16"):
        return "gray"
    return "rgb"  # RGB, RGBA, P, PA
