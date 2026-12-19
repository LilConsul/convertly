from typing import TYPE_CHECKING, Any

import pytest

pytest.importorskip("PIL")
pytest.importorskip("numpy")
import numpy as np
from PIL import Image

from convertly_core import errors
from convertly_core.core_settings import CoreSettings
from convertly_core.engine import conversion as engine
from convertly_core.framework import WebpReport, registry

if TYPE_CHECKING:
    from convertly_core.framework.progress import Progress


def _photo(name, tmp_path, size=(96, 96), mode="RGB", seed=0):
    """A smooth gradient with noise, so lossy quality matters."""
    rng = np.random.default_rng(seed)
    x = np.linspace(0, 255, size[0])
    base = np.tile(x, (size[1], 1))
    rgb = np.stack([base, base[::-1], base.T], axis=-1) + rng.normal(0, 6, (*size[::-1], 3))
    image = Image.fromarray(rgb.clip(0, 255).astype("uint8"), "RGB").convert(mode)
    path = tmp_path / name
    image.save(path)
    return path


def test_jpg_to_webp_meets_min_ssim_and_reports(tmp_path):
    src = _photo("in.jpg", tmp_path)
    result = engine.convert(src, "webp", out_dir=tmp_path / "out")
    report = result.report
    assert isinstance(report, WebpReport)
    assert report.ssim >= 0.97
    assert report.original_size == src.stat().st_size
    assert report.new_size == result.output.stat().st_size


def test_animated_gif_stays_animated(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 60, 0, 0)) for i in range(4)]
    src = tmp_path / "in.gif"
    frames[0].save(
        src, save_all=True, append_images=frames[1:], duration=[40, 80, 120, 160], loop=3
    )
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(src) as source_file, Image.open(out) as result_file:
        source: Any = source_file
        result: Any = result_file
        assert result.n_frames == source.n_frames == 4
        assert source.info["loop"] == 3  # GIF: three repeats, so four plays in all
        assert result.info["loop"] == 4  # WebP counts total plays
        got = []
        for i in range(result.n_frames):
            result.seek(i)
            result.load()  # the WebP plugin reads the frame's duration on load
            got.append(result.info["duration"])
        assert got == [40, 80, 120, 160]


def test_gif_without_loop_plays_once(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 90, 0, 0)) for i in range(2)]
    src = tmp_path / "in.gif"
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50)
    with Image.open(src) as source:
        assert "loop" not in source.info
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert result.info["loop"] == 1


def test_forever_gif_loops_forever(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 90, 0, 0)) for i in range(2)]
    src = tmp_path / "in.gif"
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50, loop=0)
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert result.info["loop"] == 0


def test_gif_with_the_largest_loop_count_converts(tmp_path):
    """GIF loop 65535 (repeats) is 65536 plays, one more than WebP can store: clamp it."""
    frames = [Image.new("RGB", (16, 16), (i * 90, 0, 0)) for i in range(2)]
    src = tmp_path / "in.gif"
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50, loop=65535)
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert result.info["loop"] == 65535


def test_apng_with_a_play_count_webp_cannot_store_converts(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 90, 0, 0)) for i in range(2)]
    src = tmp_path / "in.png"
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=50, loop=70000)
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert result.info["loop"] == 65535


def test_multi_page_tiff_becomes_a_still_webp(tmp_path):
    """TIFF pages are pages, not an animation: keep the first, like TIFF to PNG does."""
    pages = [Image.new("RGB", (16, 16), (i * 90, 0, 0)) for i in range(2)]
    src = tmp_path / "in.tiff"
    pages[0].save(src, save_all=True, append_images=pages[1:])
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert getattr(result, "n_frames", 1) == 1
        assert result.convert("RGB").getpixel((0, 0)) == (0, 0, 0)


def test_transparency_kept(tmp_path):
    src = tmp_path / "in.png"
    image = Image.new("RGBA", (32, 32), (200, 30, 30, 255))
    for x in range(16):
        for y in range(32):
            image.putpixel((x, y), (0, 0, 0, 0))
    image.save(src)
    out = engine.convert(src, "webp", out_dir=tmp_path / "out").output
    with Image.open(out) as result:
        assert "A" in result.getbands()
        alpha = result.convert("RGBA").getchannel("A")
        assert alpha.getpixel((2, 2)) == 0
        assert alpha.getpixel((30, 2)) == 255


def test_webp_to_webp_may_grow(tmp_path):
    src = tmp_path / "in.webp"
    Image.open(_photo("raw.png", tmp_path)).save(src, quality=1)
    result = engine.convert(src, "webp", out_dir=tmp_path / "out")
    report = result.report
    assert isinstance(report, WebpReport)
    assert report.original_size == src.stat().st_size
    assert report.new_size == result.output.stat().st_size
    expected = (report.original_size - report.new_size) / report.original_size * 100
    assert report.saved_percent == pytest.approx(expected, abs=0.1)


def test_lossless_with_target_size_rejected(tmp_path):
    with pytest.raises(errors.InvalidOptionsError) as caught:
        engine.convert(
            _photo("in.png", tmp_path),
            "webp",
            options={"mode": "lossless", "target_size": "10kB"},
        )
    assert "lossless" in str(caught.value.errors)
    assert "target_size" in str(caught.value.errors)


def test_min_ssim_with_target_size_rejected(tmp_path):
    with pytest.raises(errors.InvalidOptionsError) as caught:
        engine.convert(
            _photo("in.png", tmp_path),
            "webp",
            options={"min_ssim": 0.9, "target_size": "10kB"},
        )
    assert "min_ssim" in str(caught.value.errors)
    assert "target_size" in str(caught.value.errors)


def test_min_ssim_defaults_from_settings(tmp_path, use_core_settings):
    use_core_settings(CoreSettings(default_min_ssim=0.99))
    result = engine.convert(_photo("in.jpg", tmp_path), "webp", out_dir=tmp_path / "out")
    assert isinstance(result.report, WebpReport)
    assert result.report.ssim >= 0.99


def test_strip_metadata_and_resize_apply(make_image, tmp_path):
    src = make_image("in.jpg", size=(64, 32), exif={0x010F: "Maker"})
    out = engine.convert(src, "webp", out_dir=tmp_path / "a", options={"resize": "16x16"}).output
    with Image.open(out) as im:
        assert im.size == (16, 8)
        assert not im.info.get("exif")
    kept = engine.convert(
        src, "webp", out_dir=tmp_path / "b", options={"strip_metadata": False}
    ).output
    with Image.open(kept) as im:
        assert b"Maker" in im.info["exif"]


def test_target_size_too_small_is_invalid_options(tmp_path):
    with pytest.raises(errors.TargetSizeError) as caught:
        engine.convert(
            _photo("in.png", tmp_path, size=(128, 128)), "webp", options={"target_size": "10"}
        )
    assert caught.value.code == "invalid_options"


def test_progress_reported_per_encode(tmp_path):
    seen: list[Progress] = []
    engine.convert(
        _photo("in.jpg", tmp_path), "webp", out_dir=tmp_path / "out", progress=seen.append
    )
    encodes = [p.fraction for p in seen if p.stage == "encode"]
    assert len(encodes) > 3
    assert encodes == sorted(encodes)


def test_catalog_lists_webp_without_quality():
    names = set(registry.describe("webp")["properties"])
    assert {"mode", "min_ssim", "target_size", "resize", "strip_metadata"} <= names
    assert "quality" not in names


def test_label_and_min_ssim_help_name_the_real_default():
    cls = registry.find("png", "webp")

    assert cls.display_label() == "WebP"
    help_text = cls.model_fields["min_ssim"].description or ""
    assert "Default: CONVERTLY_DEFAULT_MIN_SSIM (0.97)" in help_text
