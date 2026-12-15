"""Structural similarity (SSIM, Wang et al. 2004) between two images, with NumPy only."""

import warnings
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageOps, ImageSequence

from convertly_core.core_settings import core_settings

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

_WINDOW = 11
_SIGMA = 1.5
_K1 = 0.01
_K2 = 0.03
_DYNAMIC_RANGE = 255.0
_C1 = (_K1 * _DYNAMIC_RANGE) ** 2
_C2 = (_K2 * _DYNAMIC_RANGE) ** 2
_MID_GREY = 128.0  # subtracted before squaring, so float32 keeps the variances exact enough
_BAND_ROWS = 256  # output rows filtered at a time: bounds memory whatever the image height


def _kernel(size: int) -> np.ndarray:
    """The normalised 1-D Gaussian window of ``size`` taps, as ``float32``."""
    offsets = np.arange(size, dtype=np.float64) - (size - 1) / 2
    weights = np.exp(-(offsets**2) / (2 * _SIGMA**2))
    return (weights / weights.sum()).astype(np.float32)


def _filter(values: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Gaussian-filter ``values`` (rows, then columns), keeping only the valid region."""
    size = len(kernel)
    rows, cols = values.shape
    horizontal = kernel[0] * values[:, : cols - size + 1]
    for i in range(1, size):
        horizontal += kernel[i] * values[:, i : cols - size + 1 + i]
    out = kernel[0] * horizontal[: rows - size + 1, :]
    for i in range(1, size):
        out += kernel[i] * horizontal[i : rows - size + 1 + i, :]
    return out


def _luminance(image: Image.Image) -> np.ndarray:
    """8-bit luminance (``uint8``), composited on white first when the image has alpha.

    Compositing an opaque image changes nothing, so each side can be converted on its own
    and two images still meet on the same background.
    """
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba)
    return np.asarray(image.convert("L"), dtype=np.uint8)


def _centred(luma: np.ndarray) -> np.ndarray:
    return luma.astype(np.float32) - np.float32(_MID_GREY)


def _bands(height: int, size: int) -> Iterator[tuple[int, int]]:
    """``(first, end)`` output rows of each band; a band reads rows ``first`` to ``end + size - 1``."""
    out_rows = height - size + 1
    for first in range(0, out_rows, _BAND_ROWS):
        yield first, min(first + _BAND_ROWS, out_rows)


class _Plane:
    """One image's side of SSIM: its luminance and its Gaussian mean and variance maps."""

    def __init__(self, image: Image.Image) -> None:
        self.size = image.size
        self.luma = _luminance(image)
        height, width = self.luma.shape
        window = min(_WINDOW, height, width)
        if window % 2 == 0:
            window -= 1
        self.kernel = _kernel(window)
        shape = (height - window + 1, width - window + 1)
        self.mean = np.empty(shape, dtype=np.float32)
        self.var = np.empty(shape, dtype=np.float32)
        for first, end in _bands(height, window):
            x = _centred(self.luma[first : end + window - 1])
            self.mean[first:end] = mean = _filter(x, self.kernel)
            self.var[first:end] = _filter(x * x, self.kernel) - mean * mean

    def score(self, image: Image.Image) -> float:
        """Mean SSIM of ``image`` against this plane."""
        if image.size != self.size:
            raise ValueError(f"images differ in size: {self.size} vs {image.size}")
        other = _luminance(image)
        window = len(self.kernel)
        c1, c2 = np.float32(_C1), np.float32(_C2)
        shift = np.float32(_MID_GREY)
        total = 0.0
        for first, end in _bands(other.shape[0], window):
            x = _centred(self.luma[first : end + window - 1])
            y = _centred(other[first : end + window - 1])
            mean_y = _filter(y, self.kernel)
            var_y = _filter(y * y, self.kernel) - mean_y * mean_y
            cov_part = _filter(x * y, self.kernel)
            mean_x, var_x = self.mean[first:end], self.var[first:end]
            cov = cov_part - mean_x * mean_y
            # Means go back to 0..255: the luminance term is not shift-invariant.
            mx, my = mean_x + shift, mean_y + shift
            score = ((2 * mx * my + c1) * (2 * cov + c2)) / (
                (mx * mx + my * my + c1) * (var_x + var_y + c2)
            )
            total += float(score.sum(dtype=np.float64))
        return total / self.mean.size


class Reference:
    """The frames a search compares its candidates with, filtered once and reused.

    Holds 9 bytes per pixel and frame (luminance, mean and variance maps), instead of
    filtering the reference side again for every candidate.
    """

    def __init__(self, frames: Sequence[Image.Image]) -> None:
        self._planes = [_Plane(frame) for frame in frames]

    def score(self, frames: Sequence[Image.Image]) -> float:
        """The worst (minimum) SSIM of ``frames`` against the reference, frame by frame.

        Raises:
            ValueError: The frame counts differ, or a pair differs in size.
        """
        if len(frames) != len(self._planes):
            raise ValueError(f"frame counts differ: {len(self._planes)} vs {len(frames)}")
        return min(plane.score(frame) for plane, frame in zip(self._planes, frames, strict=True))


def ssim(a: Image.Image, b: Image.Image) -> float:
    """Mean SSIM of two same-sized images, from 1.0 (identical) down.

    Uses an 11x11 Gaussian window (sigma 1.5) on 8-bit luminance, in ``float32`` and in bands
    of rows, so memory does not grow with the image height. When either image has alpha,
    both are composited onto the same white background first, so pixels transparent in both
    do not change the score. A side shorter than the window shrinks the window to fit.

    Raises:
        ValueError: The images differ in size.
    """
    return Reference([a]).score([b])


def ssim_frames(a: Sequence[Image.Image], b: Sequence[Image.Image]) -> float:
    """The worst (minimum) ``ssim`` over paired frames.

    Raises:
        ValueError: The frame counts differ, or a pair differs in size.
    """
    if len(a) != len(b):
        raise ValueError(f"frame counts differ: {len(a)} vs {len(b)}")
    return Reference(a).score(b)


@dataclass(frozen=True)
class Similarity:
    """How alike two image files look: the SSIM score and whether `b` was resized to match."""

    score: float
    resized: bool


def open_image(path: Path) -> Image.Image:
    """Open ``path`` with Pillow, held to ``CONVERTLY_MAX_IMAGE_PIXELS`` like the converters.

    Raises:
        Image.DecompressionBombError: The image has more pixels than the limit; the message
            names the file and the limit, ready to show.
        OSError: The file cannot be read as an image.
    """
    limit = core_settings.max_image_pixels
    Image.MAX_IMAGE_PIXELS = limit
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            return Image.open(path)
        except Image.DecompressionBombWarning, Image.DecompressionBombError:
            message = f"{path.name} has too many pixels (the limit is {limit:,})"
            raise Image.DecompressionBombError(message) from None


def _decode(path: Path) -> list[Image.Image]:
    """Every frame of the image at ``path``, upright (EXIF orientation applied)."""
    with open_image(path) as image:
        return [ImageOps.exif_transpose(f.copy()) for f in ImageSequence.Iterator(image)]


def compare_files(a: Path, b: Path) -> Similarity:
    """Compare two image files with SSIM.

    ``b`` is resized to ``a``'s size (LANCZOS) when they differ. When the frame counts differ,
    only the first frame of each is compared.

    Raises:
        OSError: A file cannot be read as an image (PIL's ``UnidentifiedImageError`` is one).
        Image.DecompressionBombError: A file has more pixels than ``CONVERTLY_MAX_IMAGE_PIXELS``.
    """
    frames_a, frames_b = _decode(a), _decode(b)
    if len(frames_a) != len(frames_b):
        frames_a, frames_b = frames_a[:1], frames_b[:1]
    size = frames_a[0].size
    resized = any(f.size != size for f in frames_b)
    if resized:
        frames_b = [f.resize(size, Image.Resampling.LANCZOS) for f in frames_b]
    return Similarity(ssim_frames(frames_a, frames_b), resized)
