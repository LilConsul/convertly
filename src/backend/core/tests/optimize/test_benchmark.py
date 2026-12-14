import io

import pytest

pytest.importorskip("PIL")
pytest.importorskip("numpy")


from convertly_core.optimize.benchmark import run_benchmark, sample_images
from convertly_core.optimize.ssim import ssim_frames
from convertly_core.optimize.webp import Animation, decode, encode

MIN_SSIM = 0.95


def _small_set():
    full = sample_images()
    return [(name, image.crop((0, 0, 64, 64))) for name, image in full]


def _bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def test_samples_are_deterministic():
    a, b = sample_images(), sample_images()

    assert [n for n, _ in a] == ["gradient", "noise", "text", "flat", "photo-like", "transparent"]
    assert all(i.size == (512, 512) for _, i in a)
    assert [(n, _bytes(i)) for n, i in a] == [(n, _bytes(i)) for n, i in b]


def test_baseline_quality_passes_every_image():
    images = _small_set()
    result = run_benchmark(images, min_ssim=MIN_SSIM)

    assert all(s.baseline_ssim >= MIN_SSIM for s in result.images)
    assert result.baseline_passes
    assert result.baseline_misses == 0
    if result.baseline_quality > 1:
        below = []
        for _, image in images:
            anim = Animation([image.convert("RGBA" if "A" in image.getbands() else "RGB")])
            data = encode(anim, lossless=False, quality=result.baseline_quality - 1, method=4)
            below.append(ssim_frames(anim.frames, decode(data)))
        assert any(score < MIN_SSIM for score in below)


def test_ours_meets_min_ssim_everywhere():
    result = run_benchmark(_small_set(), min_ssim=MIN_SSIM)

    assert all(s.ours_ssim >= MIN_SSIM for s in result.images)


def test_headline_over_total_bytes():
    seen = []
    result = run_benchmark(_small_set(), min_ssim=MIN_SSIM, on_image=seen.append)

    assert seen == [s.name for s in result.images]
    assert result.ours_total == sum(s.ours_size for s in result.images)
    assert result.baseline_total == sum(s.baseline_size for s in result.images)
    assert result.saved_percent == round((1 - result.ours_total / result.baseline_total) * 100, 1)


def test_baseline_that_cannot_reach_the_bar_is_marked():
    noise = dict(_small_set())["noise"]

    result = run_benchmark([("noise", noise)], min_ssim=1.0)

    assert result.baseline_quality == 100
    assert not result.baseline_passes
    assert result.baseline_misses == 1
