import json

import pytest

from cli.tests.conftest import run

pytest.importorskip("PIL")
pytest.importorskip("numpy")


def _gradient(path, size=(64, 64)):
    from PIL import Image

    image = Image.new("RGB", size)
    width, height = size
    image.putdata(
        [
            (x * 255 // width, y * 255 // height, (x + y) % 256)
            for y in range(height)
            for x in range(width)
        ]
    )
    image.save(path)
    return path


def test_compare_png_and_its_webp(tmp_path):
    from convertly_core.engine.conversion import convert

    a = _gradient(tmp_path / "a.png")
    b = convert(a, "webp", out_dir=tmp_path / "out").output

    r = run("compare", a, b, "--json")

    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["a"] == {"file": str(a), "format": "png", "size": a.stat().st_size}
    assert data["b"]["format"] == "webp"
    assert data["difference_bytes"] == b.stat().st_size - a.stat().st_size
    assert data["difference_percent"] == pytest.approx(
        100 * (b.stat().st_size - a.stat().st_size) / a.stat().st_size
    )
    assert data["ssim"] >= 0.97
    assert data["resized"] is False
    assert data["note"] is None


def test_compare_plain_output_is_ascii(tmp_path):
    a = _gradient(tmp_path / "a.png")
    b = _gradient(tmp_path / "b.png")

    r = run("compare", a, b, "--no-color")

    assert r.exit_code == 0
    assert "SSIM" in r.stdout
    assert "1.0000" in r.stdout
    assert all(ord(c) < 128 for c in r.stdout)


def test_compare_reports_resize(tmp_path):
    a = _gradient(tmp_path / "a.png", (64, 64))
    b = _gradient(tmp_path / "b.png", (32, 32))

    data = json.loads(run("compare", a, b, "--json").stdout)

    assert data["resized"] is True
    assert data["ssim"] is not None
    assert "resized" in run("compare", a, b, "--no-color").stdout


def test_compare_non_images_sizes_only(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("hello world")
    b.write_text("hello")

    r = run("compare", a, b, "--json")

    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["ssim"] is None
    assert data["note"] == "No similarity score: only images are compared"
    assert data["difference_bytes"] == -6


def test_compare_missing_file_exit_3(png, tmp_path):
    r = run("compare", png, tmp_path / "nope.png")

    assert r.exit_code == 3


def test_compare_unrecognised_files_sizes_only(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.dat"
    a.write_bytes(b"\x00\x01\x02\x03" * 10)
    b.write_bytes(b"\x00\x01\x02\x03" * 5)

    r = run("compare", a, b, "--json")

    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["a"]["format"] == "unknown"
    assert data["ssim"] is None
    assert data["note"] == "No similarity score: only images are compared"
    assert data["difference_bytes"] == -20


def test_compare_image_and_unrecognised_file(png, tmp_path):
    other = tmp_path / "blob.bin"
    other.write_bytes(b"\x00\x01\x02\x03" * 10)

    r = run("compare", png, other, "--no-color")

    assert r.exit_code == 0
    assert "only images are compared" in r.stdout


def test_compare_empty_file_exit_3(png, tmp_path):
    empty = tmp_path / "empty.bin"
    empty.write_bytes(b"")

    assert run("compare", empty, png).exit_code == 3
    assert run("compare", png, empty).exit_code == 3


def test_compare_error_json_matches_convert(png, tmp_path):
    r = run("compare", png, tmp_path / "nope.png", "--json")

    assert r.exit_code == 3
    error = json.loads(r.stdout)["error"]
    assert error.keys() == {"code", "message", "errors", "suggestions"}
    assert error["code"] == "invalid_input"
    assert error["errors"] == []
    assert error["suggestions"] == []


def test_compare_error_text_matches_convert(png, tmp_path):
    r = run("compare", png, tmp_path / "nope.png", "--no-color")

    assert r.stderr.startswith("Error: cannot read nope.png")


@pytest.fixture
def few_pixels(monkeypatch):
    """Hold images to 1000 pixels, as CONVERTLY_MAX_IMAGE_PIXELS=1000 would."""
    from convertly_core.core_settings import CoreSettings
    from convertly_core.optimize import ssim

    monkeypatch.setattr(ssim, "core_settings", CoreSettings(max_image_pixels=1000))


@pytest.mark.usefixtures("few_pixels")
def test_compare_too_many_pixels_is_invalid_input(tmp_path):
    a, b = _gradient(tmp_path / "a.png"), _gradient(tmp_path / "b.png")

    r = run("compare", a, b, "--json")

    assert r.exit_code == 3
    error = json.loads(r.stdout)["error"]
    assert error["code"] == "invalid_input"
    assert error["message"] == "a.png has too many pixels (the limit is 1,000)"
