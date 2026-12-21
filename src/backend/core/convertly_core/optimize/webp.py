"""The WebP search: the smallest WebP that still looks the same, or that fits a size budget.

Every function takes an `Animation` (a still image is one frame) and returns a `Candidate`.
Only the reference frames and their SSIM `Reference` (filtered once per `Animation`) are kept
in memory; each candidate is decoded, scored and dropped.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Literal

from PIL import Image

from convertly_core.core_settings import core_settings
from convertly_core.errors import TargetSizeError
from convertly_core.optimize.ssim import Reference

_MIN_QUALITY = 1
MAX_QUALITY = 100
_SEARCH_METHOD = 4
_FINAL_METHOD = 6

type OnStep = Callable[[str], None] | None


@dataclass(frozen=True)
class Animation:
    """The frames of an image and what must survive re-encoding.

    Attributes:
        frames: One RGB or RGBA image per frame (a still image has one).
        durations: Per-frame duration in ms, `None` when unknown.
        loop: Loop count, `None` when absent.
        extra: Extra `save` keyword arguments, such as `exif` or `icc_profile`.
        lossy_searches: `search_lossy` results by `min_ssim`, so the same search of these
            frames never runs twice (the benchmark needs it next to `optimize`'s own).
    """

    frames: list[Image.Image]
    durations: list[int | None] = field(default_factory=list)
    loop: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    lossy_searches: dict[float, Candidate] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    @cached_property
    def reference(self) -> Reference:
        """The frames' SSIM reference, built on first use and shared by every candidate."""
        return Reference(self.frames)


@dataclass(frozen=True)
class Candidate:
    """One encoded WebP and how it scored.

    Attributes:
        data: The WebP bytes.
        mode: `lossy` or `lossless`.
        quality: The lossy quality, `None` for lossless.
        ssim: The worst-frame SSIM against the source frames.
    """

    data: bytes
    mode: Literal["lossy", "lossless"]
    quality: int | None
    ssim: float


def encode(anim: Animation, *, lossless: bool, quality: int, method: int) -> bytes:
    """Encode all frames as one WebP."""
    kwargs: dict[str, Any] = {
        **anim.extra,
        "lossless": lossless,
        "quality": quality,
        "method": method,
    }
    first, *rest = anim.frames
    if rest:
        kwargs["save_all"] = True
        kwargs["append_images"] = rest
        if any(d is not None for d in anim.durations):
            kwargs["duration"] = [d or 0 for d in anim.durations]
        if anim.loop is not None:
            kwargs["loop"] = anim.loop
    buffer = io.BytesIO()
    first.save(buffer, "WEBP", **kwargs)
    return buffer.getvalue()


def decode(data: bytes) -> list[Image.Image]:
    """Decode every frame of a WebP, as RGBA or RGB."""
    frames = []
    with Image.open(io.BytesIO(data)) as image:
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            frames.append(image.convert("RGBA" if "A" in image.getbands() else "RGB"))
    return frames


def _score(anim: Animation, data: bytes) -> float:
    return anim.reference.score(decode(data))


def _step(on_step: OnStep, text: str) -> None:
    if on_step is not None:
        on_step(text)


def search_lossy(anim: Animation, *, min_ssim: float, on_step: OnStep = None) -> Candidate:
    """The lowest lossy quality whose decoded frames score at least `min_ssim`.

    Assumes the score rises with quality. If even quality 100 fails, returns it with its score.
    A search already run on `anim` for this `min_ssim` is returned as it was.
    """
    if (known := anim.lossy_searches.get(min_ssim)) is not None:
        return known
    low, high = _MIN_QUALITY, MAX_QUALITY
    best: Candidate | None = None
    last: Candidate | None = None
    while low <= high:
        quality = (low + high) // 2
        _step(on_step, f"quality {quality}")
        data = encode(anim, lossless=False, quality=quality, method=_SEARCH_METHOD)
        last = Candidate(data, "lossy", quality, _score(anim, data))
        if last.ssim >= min_ssim:
            best = last
            high = quality - 1
        else:
            low = quality + 1
    result = best or last
    assert result is not None  # noqa: S101 - the loop runs at least once
    anim.lossy_searches[min_ssim] = result
    return result


def fit_size(anim: Animation, *, budget: int, on_step: OnStep = None) -> Candidate:
    """The highest lossy quality whose encode is at most `budget` bytes.

    Raises:
        TargetSizeError: Even quality 1 is larger than `budget`.
    """
    low, high = _MIN_QUALITY, MAX_QUALITY
    best: tuple[int, bytes] | None = None
    smallest = 0
    while low <= high:
        quality = (low + high) // 2
        _step(on_step, f"quality {quality}")
        data = encode(anim, lossless=False, quality=quality, method=_SEARCH_METHOD)
        if quality == _MIN_QUALITY:
            smallest = len(data)
        if len(data) <= budget:
            best = (quality, data)
            low = quality + 1
        else:
            high = quality - 1
    if best is None:
        raise TargetSizeError(budget, smallest)
    quality, data = best
    return Candidate(data, "lossy", quality, _score(anim, data))


def encode_lossless(anim: Animation, *, on_step: OnStep = None) -> Candidate:
    """The lossless encode (method 4)."""
    _step(on_step, "lossless")
    data = encode(anim, lossless=True, quality=MAX_QUALITY, method=_SEARCH_METHOD)
    return Candidate(data, "lossless", None, _score(anim, data))


def _smaller(a: Candidate, b: Candidate) -> Candidate:
    return b if len(b.data) < len(a.data) else a


def _search(
    anim: Animation,
    mode: Literal["auto", "lossy", "lossless"],
    min_ssim: float,
    target_size: int | None,
    on_step: OnStep,
) -> Candidate:
    if target_size is None:
        if mode == "lossless":
            return encode_lossless(anim, on_step=on_step)
        lossy = search_lossy(anim, min_ssim=min_ssim, on_step=on_step)
        if mode == "lossy":
            return lossy
        lossless = encode_lossless(anim, on_step=on_step)
        return lossless if lossy.ssim < min_ssim else _smaller(lossless, lossy)
    if mode != "lossy":
        lossless = encode_lossless(anim, on_step=on_step)
        if len(lossless.data) <= target_size:
            return lossless
        if mode == "lossless":
            raise TargetSizeError(target_size, len(lossless.data))
    return fit_size(anim, budget=target_size, on_step=on_step)


def optimize(
    anim: Animation,
    *,
    mode: Literal["auto", "lossy", "lossless"],
    min_ssim: float,
    target_size: int | None,
    on_step: OnStep = None,
) -> Candidate:
    """Search for the best WebP, then re-encode the winner with the slow method.

    With `target_size` the result fits it (lossless first when it fits, else the highest
    lossy quality that does); without one it is the smallest at `min_ssim` or better.
    The slow encode is kept only if it is not larger and does not score below the search result.

    Raises:
        TargetSizeError: `target_size` is below what the encoder can reach.
    """
    winner = _search(anim, mode, min_ssim, target_size, on_step)
    _step(on_step, "final")
    data = encode(
        anim,
        lossless=winner.mode == "lossless",
        quality=winner.quality or MAX_QUALITY,
        method=_FINAL_METHOD,
    )
    if len(data) > len(winner.data):
        return winner
    final = Candidate(data, winner.mode, winner.quality, _score(anim, data))
    if target_size is None and final.ssim < min(min_ssim, winner.ssim):
        return winner
    return final


def encode_still(frame: Image.Image) -> bytes:
    """Optimize one rendered RGB or RGBA frame with the default WebP settings."""
    return optimize(
        Animation([frame]),
        mode="auto",
        min_ssim=core_settings.default_min_ssim,
        target_size=None,
    ).data
