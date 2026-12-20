import importlib.util
from pathlib import Path

import pytest

from convertly_core import errors
from convertly_core.engine.conversion import convert
from convertly_core.formats import detect_format
from convertly_core.framework import registry
from convertly_core.framework.catalog import catalog

IPHONE_SAMPLE = Path(__file__).parents[5] / "test-files" / "images" / "iphone-13-pro.heic"


def test_heic_round_trip(make_image, tmp_path):
    pytest.importorskip("pillow_heif")
    image = pytest.importorskip("PIL.Image")
    png = make_image("photo.png", size=(64, 48), mode="RGBA", color=(255, 0, 0, 150))

    heic = convert(png, "heif", {"quality": 85}).output
    with image.open(heic) as encoded:
        assert encoded.format == "HEIF"
    stored = heic.rename(tmp_path / "upload")
    assert detect_format(stored) == "heic"
    for target, pil_format in (("png", "PNG"), ("webp", "WEBP")):
        with image.open(convert(stored, target, out_dir=tmp_path / "out").output) as result:
            assert (result.format, result.size) == (pil_format, (64, 48))
            assert result.getchannel("A").getpixel((0, 0)) == 150
    with pytest.raises(errors.InvalidOptionsError):
        convert(stored, "png", {"quality": 85})


def test_heic_to_pdf(make_image):
    pytest.importorskip("pillow_heif")
    pikepdf = pytest.importorskip("pikepdf")
    heic = convert(make_image(size=(64, 48)), "heic").output
    with pikepdf.Pdf.open(convert(heic, "pdf").output) as pdf:
        assert len(pdf.pages) == 1


def test_iphone_heic_decodes(tmp_path):
    pytest.importorskip("pillow_heif")
    image = pytest.importorskip("PIL.Image")
    assert detect_format(IPHONE_SAMPLE) == "heic"
    result = convert(IPHONE_SAMPLE, "png", out_dir=tmp_path)
    with image.open(result.output) as png:
        png.load()
        assert (png.format, png.size) == ("PNG", (3024, 4032))


def test_missing_heif_only_disables_heic_pairs(make_image, monkeypatch):
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *args: None if name == "pillow_heif" else find_spec(name, *args),
    )
    targets = {
        (row.format, target.format): target for row in catalog().formats for target in row.targets
    }
    heic_pairs = {pair for pair in targets if "heic" in pair}
    assert {("png", "heic"), ("heic", "png"), ("heic", "pdf"), ("heic", "webp")} <= heic_pairs
    available = registry.available_names()
    for pair in heic_pairs:
        target = targets[pair]
        assert not target.available
        assert "pillow-heif not installed (install:" in (target.reason or "")
        assert registry.find(*pair).name not in available
    assert targets["png", "jpg"].available
    png = make_image()
    assert convert(png, "jpg").output.is_file()
    with pytest.raises(errors.MissingToolError, match="pillow-heif not installed"):
        convert(png, "heic")
