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


@pytest.mark.slow
def test_benchmark_default_set_prints_headline():
    r = run("benchmark", "--no-color")

    assert r.exit_code == 0
    assert "% smaller than a fixed quality" in r.stdout
    assert "SSIM >= 0.97" in r.stdout
    assert all(ord(c) < 128 for c in r.stdout)
    for name in ("gradient", "noise", "text", "flat", "photo-like", "transparent"):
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
