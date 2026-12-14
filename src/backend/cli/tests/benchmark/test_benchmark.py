import json

import pytest

from cli.tests.conftest import run

pytest.importorskip("PIL")
pytest.importorskip("numpy")


def _images(folder):
    from PIL import Image

    folder.mkdir()
    for name, colour in (("a.png", (200, 30, 30)), ("b.png", (30, 30, 200))):
        image = Image.new("RGB", (64, 64), colour)
        for i in range(64):
            image.putpixel((i, i), (255, 255, 255))
        image.save(folder / name)
    return folder


def test_benchmark_default_set_prints_headline(monkeypatch):
    from convertly_core.optimize import benchmark

    real = benchmark.sample_images
    small = [(name, image.crop((0, 0, 48, 48))) for name, image in real()[:2]]
    monkeypatch.setattr(benchmark, "sample_images", lambda: small)

    r = run("benchmark", "--no-color")

    assert r.exit_code == 0
    assert "than a fixed quality" in r.stdout
    assert "SSIM >= 0.97" in r.stdout
    assert all(ord(c) < 128 for c in r.stdout)
    for name in ("gradient", "noise"):
        assert name in r.stdout


def test_benchmark_json_shape(tmp_path):
    folder = _images(tmp_path / "imgs")

    r = run("benchmark", folder, "--json", "--min-ssim", "0.95")

    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["min_ssim"] == 0.95
    assert [i["name"] for i in data["images"]] == ["a.png", "b.png"]
    assert data["ours_total"] == sum(i["ours_size"] for i in data["images"])
    assert data["baseline_total"] == sum(i["baseline_size"] for i in data["images"])
    assert {"saved_percent", "baseline_quality", "skipped"} <= data.keys()
    assert all(i["ours_ssim"] >= 0.95 for i in data["images"])


def test_benchmark_skips_non_images_with_note(tmp_path):
    folder = _images(tmp_path / "imgs")
    (folder / "notes.txt").write_text("hello")

    r = run("benchmark", folder, "--no-color")

    assert r.exit_code == 0
    assert "skipped notes.txt" in r.output
    assert "a.png" in r.stdout
    assert "notes.txt" not in r.stdout


def test_benchmark_min_ssim_flag(tmp_path):
    folder = _images(tmp_path / "imgs")

    r = run("benchmark", folder, "--no-color", "--min-ssim", "0.9")

    assert r.exit_code == 0
    assert "SSIM >= 0.9" in r.stdout


def test_benchmark_without_images_is_invalid_input(tmp_path):
    (tmp_path / "x.txt").write_text("hello")

    r = run("benchmark", tmp_path / "x.txt", "--json")

    assert r.exit_code == 3
    assert json.loads(r.stdout)["error"]["code"] == "invalid_input"


def test_benchmark_error_json_matches_convert(tmp_path):
    r = run("benchmark", tmp_path / "nope", "--json")

    assert r.exit_code == 3
    error = json.loads(r.stdout)["error"]
    assert error == {
        "code": "invalid_input",
        "message": "cannot read nope: no such file or folder",
        "errors": [],
        "suggestions": [],
    }


def test_benchmark_error_text_matches_convert(tmp_path):
    r = run("benchmark", tmp_path / "nope", "--no-color")

    assert r.exit_code == 3
    assert r.stderr == "Error: cannot read nope: no such file or folder\n"


def _result(*, ours_total, baseline_ssim=0.99, min_ssim=0.97):
    from convertly_core.optimize.benchmark import BenchmarkResult, ImageScore

    image = ImageScore("a.png", 1000, ours_total, "lossy", 80, 0.98, 500, baseline_ssim)
    return BenchmarkResult(
        min_ssim=min_ssim,
        baseline_quality=90 if baseline_ssim >= min_ssim else 100,
        images=[image],
        ours_total=ours_total,
        baseline_total=500,
        baseline_passes=baseline_ssim >= min_ssim,
    )


def test_headline_when_smaller():
    from convertly_cli.benchmark.command import headline

    text = headline(_result(ours_total=400), ascii_only=True)

    assert text == "20% smaller than a fixed quality (90) at the same guaranteed SSIM >= 0.97"


def test_headline_when_larger_says_larger():
    from convertly_cli.benchmark.command import headline

    text = headline(_result(ours_total=600), ascii_only=True)

    assert text == "20% larger than a fixed quality (90) at the same guaranteed SSIM >= 0.97"


def test_headline_when_the_baseline_misses_the_bar():
    from convertly_cli.benchmark.command import headline

    text = headline(_result(ours_total=400, baseline_ssim=0.9), ascii_only=True)

    assert text == (
        "20% smaller than the fixed quality 100, which misses SSIM >= 0.97 on 1 of 1 images"
    )
    assert "guaranteed" not in text


def test_benchmark_json_marks_a_baseline_that_misses(tmp_path):
    import numpy as np
    from PIL import Image

    folder = tmp_path / "imgs"
    folder.mkdir()
    pixels = np.random.default_rng(0).integers(0, 256, (32, 32, 3), dtype=np.uint8)
    Image.fromarray(pixels, "RGB").save(folder / "noise.png")

    r = run("benchmark", folder, "--json", "--min-ssim", "1.0")

    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["baseline_passes"] is False
    assert data["baseline_quality"] == 100


def test_benchmark_json_marks_a_baseline_that_passes(tmp_path):
    r = run("benchmark", _images(tmp_path / "imgs"), "--json", "--min-ssim", "0.95")

    assert json.loads(r.stdout)["baseline_passes"] is True


@pytest.fixture
def few_pixels(monkeypatch):
    """Hold images to 1000 pixels, as CONVERTLY_MAX_IMAGE_PIXELS=1000 would."""
    from convertly_core.core_settings import CoreSettings
    from convertly_core.optimize import ssim

    monkeypatch.setattr(ssim, "core_settings", CoreSettings(max_image_pixels=1000))


@pytest.mark.usefixtures("few_pixels")
def test_benchmark_too_many_pixels_is_invalid_input(tmp_path):
    folder = _images(tmp_path / "imgs")

    r = run("benchmark", folder, "--no-color")

    assert r.exit_code == 3
    assert r.stderr == "Error: a.png has too many pixels (the limit is 1,000)\n"
