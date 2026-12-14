"""Structural similarity (SSIM, Wang et al. 2004) between two images, with NumPy only."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageOps, ImageSequence

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

_WINDOW = 11
_SIGMA = 1.5
_K1 = 0.01
_K2 = 0.03
_DYNAMIC_RANGE = 255.0


def _kernel(size: int) -> np.ndarray:
    """The normalised 1-D Gaussian window of ``size`` taps."""
    offsets = np.arange(size, dtype=np.float64) - (size - 1) / 2
    weights = np.exp(-(offsets**2) / (2 * _SIGMA**2))
    return weights / weights.sum()


def _filter(values: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Gaussian-filter ``values`` (rows, then columns), keeping only the valid region."""
    size = len(kernel)
    rows, cols = values.shape
    horizontal = sum(kernel[i] * values[:, i : cols - size + 1 + i] for i in range(size))
    return sum(kernel[i] * horizontal[i : rows - size + 1 + i, :] for i in range(size))


def _luminance(a: Image.Image, b: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """Both images as ``float64`` 8-bit luminance, composited on white if either has alpha."""
    if a.size != b.size:
        raise ValueError(f"images differ in size: {a.size} vs {b.size}")
    if "A" in a.getbands() or "A" in b.getbands() or "transparency" in {**a.info, **b.info}:
        pair = []
        for image in (a, b):
            rgba = image.convert("RGBA")
            white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            pair.append(Image.alpha_composite(white, rgba))
        a, b = pair
    return (
        np.asarray(a.convert("L"), dtype=np.float64),
        np.asarray(b.convert("L"), dtype=np.float64),
    )


def ssim(a: Image.Image, b: Image.Image) -> float:
    """Mean SSIM of two same-sized images, from 1.0 (identical) down.

    Uses an 11x11 Gaussian window (sigma 1.5) on 8-bit luminance. When either image has alpha,
    both are composited onto the same white background first, so pixels transparent in both do
    not change the score. A side shorter than the window shrinks the window to fit.

    Raises:
        ValueError: The images differ in size.
    """
    x, y = _luminance(a, b)
    height, width = x.shape
    size = min(_WINDOW, height, width)
    if size % 2 == 0:
        size -= 1
    kernel = _kernel(size)

    mean_x = _filter(x, kernel)
    mean_y = _filter(y, kernel)
    var_x = _filter(x * x, kernel) - mean_x**2
    var_y = _filter(y * y, kernel) - mean_y**2
    cov = _filter(x * y, kernel) - mean_x * mean_y

    c1 = (_K1 * _DYNAMIC_RANGE) ** 2
    c2 = (_K2 * _DYNAMIC_RANGE) ** 2
    score = ((2 * mean_x * mean_y + c1) * (2 * cov + c2)) / (
        (mean_x**2 + mean_y**2 + c1) * (var_x + var_y + c2)
    )
    return float(score.mean())


def ssim_frames(a: Sequence[Image.Image], b: Sequence[Image.Image]) -> float:
    """The worst (minimum) ``ssim`` over paired frames.

    Raises:
        ValueError: The frame counts differ, or a pair differs in size.
    """
    if len(a) != len(b):
        raise ValueError(f"frame counts differ: {len(a)} vs {len(b)}")
    return min(ssim(x, y) for x, y in zip(a, b, strict=True))


@dataclass(frozen=True)
class Similarity:
    """How alike two image files look: the SSIM score and whether `b` was resized to match."""

    score: float
    resized: bool


def _decode(path: Path) -> list[Image.Image]:
    """Every frame of the image at ``path``, upright (EXIF orientation applied)."""
    with Image.open(path) as image:
        return [ImageOps.exif_transpose(f.copy()) for f in ImageSequence.Iterator(image)]


def compare_files(a: Path, b: Path) -> Similarity:
    """Compare two image files with SSIM.

    ``b`` is resized to ``a``'s size (LANCZOS) when they differ. When the frame counts differ,
    only the first frame of each is compared.

    Raises:
        OSError: A file cannot be read as an image (PIL's ``UnidentifiedImageError`` is one).
    """
    frames_a, frames_b = _decode(a), _decode(b)
    if len(frames_a) != len(frames_b):
        frames_a, frames_b = frames_a[:1], frames_b[:1]
    size = frames_a[0].size
    resized = any(f.size != size for f in frames_b)
    if resized:
        frames_b = [f.resize(size, Image.Resampling.LANCZOS) for f in frames_b]
    return Similarity(ssim_frames(frames_a, frames_b), resized)
