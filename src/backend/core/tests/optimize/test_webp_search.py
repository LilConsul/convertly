import io

import numpy as np
import pytest
from PIL import Image

from convertly_core.errors import InvalidOptionsError, TargetSizeError
from convertly_core.optimize import webp
from convertly_core.optimize.ssim import ssim_frames
from convertly_core.optimize.webp import (
    Animation,
    decode,
    encode,
    fit_size,
    optimize,
    search_lossy,
)

MIN_SSIM = 0.97


def _smooth() -> Animation:
    rng = np.random.default_rng(1)
    y, x = np.mgrid[0:64, 0:64]
    base = np.stack([x * 4, y * 4, (x + y) * 2], axis=-1).astype(np.float64)
    pixels = np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8)
    return Animation([Image.fromarray(pixels, "RGB")], [None], None, {})


def _noise() -> Animation:
    rng = np.random.default_rng(2)
    pixels = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
    return Animation([Image.fromarray(pixels, "RGB")], [None], None, {})


def _flat() -> Animation:
    return Animation([Image.new("RGB", (64, 64), (200, 30, 30))], [None], None, {})


def test_lossy_passes_min_ssim():
    anim = _smooth()
    c = search_lossy(anim, min_ssim=MIN_SSIM)
    assert c.mode == "lossy"
    assert ssim_frames(anim.frames, decode(c.data)) >= MIN_SSIM


def test_lossy_picks_lowest_passing_quality():
    anim = _smooth()
    c = search_lossy(anim, min_ssim=MIN_SSIM)
    assert c.quality is not None
    assert c.quality > 1
    lower = encode(anim, lossless=False, quality=c.quality - 1, method=4)
    assert ssim_frames(anim.frames, decode(lower)) < MIN_SSIM


def test_lossy_encodes_about_seven_times():
    steps: list[str] = []
    search_lossy(_smooth(), min_ssim=MIN_SSIM, on_step=steps.append)
    assert 1 <= len(steps) <= 8
    assert all(s.startswith("quality ") for s in steps)


def test_lossy_returns_quality_100_when_nothing_passes():
    c = search_lossy(_noise(), min_ssim=1.0)
    assert c.quality == 100
    assert c.ssim < 1.0


def test_auto_keeps_smaller():
    flat = optimize(_flat(), mode="auto", min_ssim=MIN_SSIM, target_size=None)
    noise = optimize(_noise(), mode="auto", min_ssim=MIN_SSIM, target_size=None)
    assert flat.mode == "lossless"
    assert noise.mode == "lossy"


def test_auto_returns_lossless_when_lossy_misses_min_ssim():
    c = optimize(_noise(), mode="auto", min_ssim=1.0, target_size=None)
    assert c.mode == "lossless"


def test_fit_size_fits_budget():
    anim = _smooth()
    budget = len(encode(anim, lossless=False, quality=50, method=4)) + 1
    c = fit_size(anim, budget=budget)
    assert len(c.data) <= budget
    assert c.quality is not None
    assert len(encode(anim, lossless=False, quality=c.quality + 1, method=4)) > budget


def test_fit_size_unreachable_raises():
    anim = _smooth()
    smallest = len(encode(anim, lossless=False, quality=1, method=4))
    with pytest.raises(TargetSizeError) as info:
        fit_size(anim, budget=10)
    assert isinstance(info.value, InvalidOptionsError)
    assert info.value.code == "invalid_options"
    assert info.value.smallest == smallest
    assert "Cannot reach 10 B" in str(info.value)


def test_auto_with_budget_prefers_lossless_that_fits():
    anim = _flat()
    c = optimize(anim, mode="auto", min_ssim=MIN_SSIM, target_size=100_000)
    assert c.mode == "lossless"
    lossy = optimize(_smooth(), mode="auto", min_ssim=MIN_SSIM, target_size=1500)
    assert lossy.mode == "lossy"
    assert len(lossy.data) <= 1500


def test_lossless_with_unreachable_budget_raises():
    with pytest.raises(TargetSizeError):
        optimize(_noise(), mode="lossless", min_ssim=MIN_SSIM, target_size=10)


def test_final_encode_never_drops_below_min_ssim(monkeypatch):
    anim = _smooth()
    real = webp.encode
    worse = Animation([Image.new("RGB", (64, 64), (0, 0, 0))], [None], None, {})

    def fake(a, *, lossless, quality, method):
        if method == 6:
            return real(worse, lossless=lossless, quality=quality, method=method)
        return real(a, lossless=lossless, quality=quality, method=method)

    monkeypatch.setattr(webp, "encode", fake)
    c = optimize(anim, mode="lossy", min_ssim=MIN_SSIM, target_size=None)
    assert ssim_frames(anim.frames, decode(c.data)) >= MIN_SSIM


@pytest.mark.parametrize(
    ("mode", "target_size"), [("auto", None), ("lossless", None), ("auto", 100_000)]
)
def test_optimize_filters_the_reference_once(monkeypatch, mode, target_size):
    built = []
    real = webp.Reference

    def counting(frames):
        built.append(frames)
        return real(frames)

    monkeypatch.setattr(webp, "Reference", counting)
    optimize(_smooth(), mode=mode, min_ssim=MIN_SSIM, target_size=target_size)
    assert len(built) == 1


def test_animation_keeps_frames_timing_and_loop():
    frames = [
        Image.new("RGB", (64, 64), color) for color in ((255, 0, 0), (0, 0, 255), (0, 255, 0))
    ]
    anim = Animation(frames, [50, 100, 150], 3, {})
    data = encode(anim, lossless=True, quality=100, method=4)
    with Image.open(io.BytesIO(data)) as image:
        assert getattr(image, "n_frames", 1) == 3
        assert image.info["loop"] == 3
        durations = []
        for i in range(3):
            image.seek(i)
            image.load()
            durations.append(image.info["duration"])
    assert durations == [50, 100, 150]
