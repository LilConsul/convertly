"""The WebP benchmark: the optimizer against one fixed quality at the same guaranteed SSIM.

The baseline is the cheapest single quality a user could pick up front and still be sure every
image of the set reaches `min_ssim`, which is what a fixed setting has to do without a search.
"""

import io
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from convertly_core.optimize.ssim import ssim_frames
from convertly_core.optimize.webp import (
    Animation,
    decode,
    encode,
    optimize,
    search_lossy,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

_SIZE = 512
_HALF = 0.5
_MAX_QUALITY = 100
_BASELINE_METHOD = 4  # Pillow's default


@dataclass(frozen=True, slots=True)
class ImageScore:
    """One image: what the optimizer and the fixed-quality baseline made of it."""

    name: str
    original_size: int
    ours_size: int
    ours_mode: Literal["lossy", "lossless"]
    ours_quality: int | None
    ours_ssim: float
    baseline_size: int
    baseline_ssim: float


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    """The whole run: every image and the totals the headline is computed from."""

    min_ssim: float
    baseline_quality: int
    images: list[ImageScore]
    ours_total: int
    baseline_total: int

    @property
    def saved_percent(self) -> float:
        """How much smaller the optimizer's total is than the baseline's, to one decimal."""
        return round((1 - self.ours_total / self.baseline_total) * 100, 1)


def _gradient() -> Image.Image:
    x = np.linspace(0, 255, _SIZE)
    r, g = np.meshgrid(x, x)
    b = (r + g) / 2
    return Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8), "RGB")


def _noise(rng: np.random.Generator) -> Image.Image:
    return Image.fromarray(rng.integers(0, 256, (_SIZE, _SIZE, 3), dtype=np.uint8), "RGB")


def _text(rng: np.random.Generator) -> Image.Image:
    image = Image.new("RGB", (_SIZE, _SIZE), "white")
    draw = ImageDraw.Draw(image)
    for row in range(0, _SIZE, 16):
        x = 8
        while x < _SIZE - 40:
            width = int(rng.integers(12, 60))
            draw.rectangle((x, row + 3, x + width, row + 11), fill=(20, 20, 20))
            x += width + int(rng.integers(6, 14))
    draw.line((0, 0, _SIZE, _SIZE), fill=(200, 0, 0), width=2)
    return image


def _flat(rng: np.random.Generator) -> Image.Image:
    image = Image.new("RGB", (_SIZE, _SIZE), (240, 235, 220))
    draw = ImageDraw.Draw(image)
    for _ in range(14):
        x, y = (int(v) for v in rng.integers(0, _SIZE - 120, 2))
        w, h = (int(v) for v in rng.integers(40, 200, 2))
        colour = tuple(int(v) for v in rng.integers(0, 256, 3))
        if rng.random() < _HALF:
            draw.rectangle((x, y, x + w, y + h), fill=colour)
        else:
            draw.ellipse((x, y, x + w, y + h), fill=colour)
    return image


def _photo_like(rng: np.random.Generator) -> Image.Image:
    noise = Image.fromarray(rng.integers(0, 256, (_SIZE, _SIZE, 3), dtype=np.uint8), "RGB")
    soft = noise.filter(ImageFilter.GaussianBlur(6))
    return Image.blend(_gradient(), soft, 0.5)


def _transparent(rng: np.random.Generator) -> Image.Image:
    image = Image.new("RGBA", (_SIZE, _SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for _ in range(10):
        x, y = (int(v) for v in rng.integers(0, _SIZE - 160, 2))
        size = int(rng.integers(50, 160))
        colour = (*(int(v) for v in rng.integers(0, 256, 3)), int(rng.integers(120, 256)))
        draw.ellipse((x, y, x + size, y + size), fill=colour)
    return image


def sample_images() -> list[tuple[str, Image.Image]]:
    """The built-in set: six 512x512 images, identical on every call (seed 0)."""
    rng = np.random.default_rng(0)
    return [
        ("gradient", _gradient()),
        ("noise", _noise(rng)),
        ("text", _text(rng)),
        ("flat", _flat(rng)),
        ("photo-like", _photo_like(rng)),
        ("transparent", _transparent(rng)),
    ]


def _png_size(image: Image.Image) -> int:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.tell()


def _frame(image: Image.Image) -> Image.Image:
    return image.convert("RGBA" if "A" in image.getbands() else "RGB")


def _baseline(animations: list[Animation], floor: int, min_ssim: float) -> tuple[int, list[bytes]]:
    """The lowest quality from `floor` up at which every image scores `min_ssim`, with its encodes."""
    quality = floor
    while True:
        encodes = [
            encode(a, lossless=False, quality=quality, method=_BASELINE_METHOD) for a in animations
        ]
        passes = all(
            ssim_frames(a.frames, decode(data)) >= min_ssim
            for a, data in zip(animations, encodes, strict=True)
        )
        if passes or quality >= _MAX_QUALITY:
            return quality, encodes
        quality += 1


def run_benchmark(
    images: Sequence[tuple[str, Image.Image]],
    *,
    min_ssim: float,
    on_image: Callable[[str], None] | None = None,
) -> BenchmarkResult:
    """Optimize every image, then find the one fixed quality that holds `min_ssim` for all.

    The baseline starts at the highest quality the per-image lossy search needed and goes up
    by one until every image passes (at most 100).
    """
    animations = [Animation([_frame(image)]) for _, image in images]
    ours = []
    needed = []
    for (name, _), anim in zip(images, animations, strict=True):
        if on_image is not None:
            on_image(name)
        ours.append(optimize(anim, mode="auto", min_ssim=min_ssim, target_size=None))
        needed.append(search_lossy(anim, min_ssim=min_ssim).quality or _MAX_QUALITY)
    quality, encodes = _baseline(animations, max(needed), min_ssim)
    scores = [
        ImageScore(
            name=name,
            original_size=_png_size(image),
            ours_size=len(candidate.data),
            ours_mode=candidate.mode,
            ours_quality=candidate.quality,
            ours_ssim=candidate.ssim,
            baseline_size=len(data),
            baseline_ssim=ssim_frames(anim.frames, decode(data)),
        )
        for (name, image), anim, candidate, data in zip(
            images, animations, ours, encodes, strict=True
        )
    ]
    return BenchmarkResult(
        min_ssim=min_ssim,
        baseline_quality=quality,
        images=scores,
        ours_total=sum(s.ours_size for s in scores),
        baseline_total=sum(s.baseline_size for s in scores),
    )
