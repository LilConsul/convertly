"""What the Pillow-based raster converters share: decoding, orientation, resizing, pixel modes."""

import io
import warnings
from abc import ABC
from typing import TYPE_CHECKING, Any, override

from convertly_core.core_settings import core_settings
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.framework import Converter
from convertly_core.framework.options import Resizable, StripMetadata

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

    from PIL.Image import Image

_MAX_8BIT = 255
_UNKNOWN_DURATION_MS = 100  # for a frame without a duration, when other frames have one
_EXIF_ORIENTATION = 274
_EXIF_GPS = 34853
_ORIENTATIONS = {
    2: "mirrored",
    3: "rotated 180°",
    4: "flipped",
    5: "transposed",
    6: "rotated 90°",
    7: "transversed",
    8: "rotated 270°",
}
_BIT_DEPTHS = {"1": 1, "I": 32, "F": 32}
_FIXED_MODES = {"ico": "RGBA", "pbm": "1", "pgm": "L", "ppm": "RGB"}
_JPEG2000_MODES = {"L", "LA", "RGB", "RGBA", "CMYK"}

# Pillow's `Image.info`: mostly string keys, but some plugins use (int, int) tuples.
type ImageInfo = dict[str | tuple[int, int], Any]


def open_image(src: Path, *, passthrough: Collection[str] = ()) -> Any:
    """Check pixel limits before decoding pixels or embedding a compressed image."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = core_settings.max_image_pixels
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            im = Image.open(src)
            if im.format not in passthrough:
                im.load()
                if im.format == "PPM" and im.mode == "I":
                    # Pillow exposes 16-bit PGM samples as 32-bit integers.
                    with im:
                        pgm = im.convert("I;16")
                        pgm.format = im.format
                    return pgm
        except Image.DecompressionBombWarning, Image.DecompressionBombError:
            raise InputTooLargeError(f"{src.name} has too many pixels") from None
        except OSError, SyntaxError:
            raise InvalidInputError(f"{src.name} is not a readable image") from None
    return im


class RasterConverter(Converter, StripMetadata, Resizable, ABC):
    """Base of the converters that read raster images with Pillow. Not registered itself."""

    @classmethod
    @override
    def describe_file(cls, path: Path) -> dict[str, str]:
        """Size, colour mode, bit depth, frames, EXIF (orientation, GPS) and colour profile."""
        from PIL import Image

        try:
            with Image.open(path) as im:
                return _describe(im)
        except OSError, SyntaxError, ValueError, Image.DecompressionBombError:
            return {}

    def _read(
        self, src: Path, *, all_frames: bool, frames_from: Collection[str] | None = None
    ) -> tuple[list[Any], ImageInfo, str]:
        """Decode `src` into upright frames (all of them, or only the first).

        With `frames_from` (Pillow format names), all frames are kept only for those formats.

        Returns:
            The frames, the image info (EXIF of the upright image, per-frame `durations`,
            all known or all `None`), and the source's pixel mode.

        Raises:
            InputTooLargeError: The image has too many pixels.
            InvalidInputError: The file is not a readable image.
        """
        from PIL import ImageOps, ImageSequence

        self.report_progress(0.1, "decode")
        with open_image(src) as im:
            info = dict(im.info)
            info["format"] = im.format
            source_mode = im.mode
            keep_frames = (
                all_frames
                and im.format != "PSD"  # Pillow exposes layers as frames after the composite
                and getattr(im, "n_frames", 1) > 1
                and (frames_from is None or im.format in frames_from)
            )
            frames = [f.copy() for f in ImageSequence.Iterator(im)] if keep_frames else [im.copy()]
        info["durations"] = _durations(frames)

        frames = [ImageOps.exif_transpose(f) for f in frames]
        # exif_transpose drops the orientation tag, so keep the EXIF of the upright image.
        info["exif"] = frames[0].info.get("exif") or info.get("exif")
        return frames, info, source_mode

    def _resized(self, frame: Any) -> Any:
        if self.resize is not None:
            frame.thumbnail(self.resize)
        return frame


def _durations(frames: list[Any]) -> list[int | None]:
    """Per-frame durations in ms, so uneven timing is kept; all `None` when no frame has one."""
    durations: list[int | None] = [f.info.get("duration") for f in frames]
    if all(d is None for d in durations):
        return durations
    return [_UNKNOWN_DURATION_MS if d is None else d for d in durations]


def _describe(im: Any) -> dict[str, str]:
    details: dict[str, str] = {
        "Dimensions": f"{im.width} \u00d7 {im.height}",
        "Colour mode": im.mode,
    }
    details["Bit depth"] = str(16 if im.mode.startswith("I;16") else _BIT_DEPTHS.get(im.mode, 8))
    if (frames := getattr(im, "n_frames", 1)) > 1:
        details["Frames"] = str(frames)
    exif = im.getexif()
    details["EXIF"] = "yes" if exif else "no"
    if exif:
        orientation = exif.get(_EXIF_ORIENTATION, 1)
        if orientation != 1:
            turn = _ORIENTATIONS.get(orientation, "changed")
            details["Orientation"] = f"{turn} (EXIF {orientation})"
        has_gps = _EXIF_GPS in exif or bool(exif.get_ifd(_EXIF_GPS))
        details["GPS"] = "present" if has_gps else "none"
    details["Colour profile"] = _profile_name(im.info.get("icc_profile"))
    return details


def _profile_name(icc: bytes | None) -> str:
    """The ICC profile's description, `none` without one, `embedded` when it cannot be read."""
    if icc is None or len(icc) == 0:
        return "none"
    from PIL import ImageCms

    try:
        return ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc))).strip()
    except ImageCms.PyCMSError, OSError:
        return "embedded"


def fit_mode(frame: Any, target: str) -> Any:
    """Convert `frame` to a pixel mode the target format can store, without losing tone.

    TIFF stores every mode. PNG, PGM and JPEG 2000 keep 16-bit gray. Other high-depth
    images (16/32-bit integer, float) are scaled to 8-bit gray rather than clipped.
    """
    mode = frame.mode
    if target == "tiff":
        return frame
    if mode.startswith("I;16") and target in ("png", "pgm", "jp2", "j2k"):
        # JPEG 2000 expects little-endian samples. Pillow clips a direct I;16B -> I;16 conversion.
        return frame if mode == "I;16" else frame.convert("I").convert("I;16")
    if mode in ("I", "F") or mode.startswith("I;16"):
        frame = _to_8bit(frame)
    # The raw JPEG 2000 codestream has no colour-space box to identify CMYK.
    elif mode == "YCbCr" or (mode == "CMYK" and target not in ("jpg", "jp2")):
        frame = frame.convert("RGB")
    elif target == "bmp" and mode in ("LA", "PA"):
        frame = frame.convert("RGBA")
    mode = _encoder_mode(frame, target)
    return frame.convert(mode) if mode != frame.mode else frame


def _encoder_mode(frame: Image, target: str) -> str:
    """Choose a supported mode for the encoder after normalizing the source pixels."""
    if target in _FIXED_MODES:
        return _FIXED_MODES[target]
    rgb = "RGBA" if frame.has_transparency_data else "RGB"
    if target in ("qoi", "webp", "heic"):
        return rgb
    if (
        target in ("avif", "tga", "jp2", "j2k")
        and rgb == "RGBA"
        and frame.mode not in ("LA", "RGBA")
    ):
        return "RGBA"
    if target == "pcx" and frame.mode not in ("1", "L", "P", "RGB"):
        return "RGB"
    if target in ("jp2", "j2k") and frame.mode not in _JPEG2000_MODES:
        return "L" if frame.mode == "1" else rgb
    return frame.mode


def _to_8bit(frame: Any) -> Any:
    wide = frame.convert("I") if frame.mode.startswith("I;16") else frame
    low, high = wide.getextrema()
    if frame.mode == "F" and low >= 0 and high <= 1:
        scale = _MAX_8BIT  # float images usually run from 0 to 1
    else:
        scale = 1 / 256 if high > _MAX_8BIT else 1  # 16-bit range -> 8-bit; small values stay
    return wide.point(lambda v: v * scale).convert("L")


def colour_space(mode: str) -> str:
    if mode in ("CMYK", "YCbCr", "LAB", "HSV"):
        return mode
    if mode in ("1", "L", "LA", "I", "F") or mode.startswith("I;16"):
        return "gray"
    return "rgb"  # RGB, RGBA, P, PA
