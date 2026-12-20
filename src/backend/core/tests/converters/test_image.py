import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402
from PIL.IcoImagePlugin import IcoImageFile  # noqa: E402

from convertly_core import errors  # noqa: E402
from convertly_core.converters.image import ImageConverter  # noqa: E402
from convertly_core.core_settings import CoreSettings  # noqa: E402
from convertly_core.engine import conversion as engine  # noqa: E402
from convertly_core.formats import detect_format  # noqa: E402
from convertly_core.framework import registry  # noqa: E402
from convertly_core.framework.requirements import clear_cache  # noqa: E402

PIL_NAMES = {"png": "PNG", "jpg": "JPEG", "gif": "GIF", "bmp": "BMP", "tiff": "TIFF"}


@pytest.mark.parametrize("target", PIL_NAMES)
def test_png_to_each_target(make_image, target, tmp_path):
    src = make_image("in.png")
    out = engine.convert(src, target, out_dir=tmp_path / "out").output
    with Image.open(out) as im:
        assert (im.format, im.size) == (PIL_NAMES[target], (8, 8))


@pytest.mark.parametrize(
    ("target", "pil_name"),
    [
        ("avif", "AVIF"),
        ("ico", "ICO"),
        ("tga", "TGA"),
        ("pbm", "PPM"),
        ("pgm", "PPM"),
        ("ppm", "PPM"),
        ("jp2", "JPEG2000"),
        ("j2k", "JPEG2000"),
        ("pcx", "PCX"),
        ("qoi", "QOI"),
    ],
)
def test_new_raster_formats_round_trip(make_image, tmp_path, target, pil_name):
    src = make_image("in.png", size=(64, 64), mode="RGBA", color=(255, 0, 0, 150))
    out = engine.convert(src, target, out_dir=tmp_path / "encoded").output
    with Image.open(out) as image:
        image.load()
        assert (image.format, image.size) == (pil_name, (64, 64))
    # Detection and both image converters work on stored uploads without an extension.
    stored = out.rename(tmp_path / "stored")
    assert detect_format(stored) == target
    for converted, expected in (("png", "PNG"), ("webp", "WEBP")):
        result = engine.convert(stored, converted).output
        with Image.open(result) as image:
            assert (image.format, image.size) == (expected, (64, 64))


@pytest.mark.parametrize("source", ["psd", "dds"])
def test_read_only_raster_sources(make_image, make_psd, source):
    src = make_psd if source == "psd" else make_image("image.dds", size=(2, 2))
    assert detect_format(src) == source
    for target in ("png", "webp"):
        with Image.open(engine.convert(src, target).output) as image:
            assert image.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
    with pytest.raises(errors.UnsupportedConversionError):
        registry.find("png", source)


@pytest.mark.parametrize("target", ["gif", "tiff"])
def test_psd_exports_only_the_flattened_composite(make_psd, target):
    with Image.open(make_psd) as source:
        assert getattr(source, "n_frames", 1) == 2
        source.seek(2)
        assert source.getpixel((0, 0)) == (0, 0, 255)
    with Image.open(engine.convert(make_psd, target).output) as result:
        assert getattr(result, "n_frames", 1) == 1
        assert result.convert("RGB").getpixel((0, 0)) == (255, 0, 0)


@pytest.mark.parametrize("target", ["jp2", "j2k"])
def test_jpeg2000_preserves_big_endian_16_bit_values(tmp_path, target):
    src = tmp_path / "gray.tiff"
    pixels = (128, 20000, 65535)
    data = b"".join(value.to_bytes(2, "big") for value in pixels)
    Image.frombytes("I;16B", (3, 1), data).save(src)
    with Image.open(engine.convert(src, target).output) as result:
        assert [result.getpixel((x, 0)) for x in range(3)] == list(pixels)


def test_16_bit_pgm_round_trip_keeps_precision(make_image, tmp_path):
    src = make_image("gray.png", mode="I;16", color=20000)
    pgm = engine.convert(src, "pgm").output
    with Image.open(engine.convert(pgm, "png", out_dir=tmp_path / "decoded").output) as result:
        assert result.mode.startswith("I;16")
        assert result.getpixel((0, 0)) == 20000


def test_ico_has_standard_square_sizes(make_image):
    src = make_image(size=(300, 180))
    with Image.open(engine.convert(src, "ico").output) as image:
        assert isinstance(image, IcoImageFile)
        assert image.ico.sizes() == {(side, side) for side in (16, 24, 32, 48, 64, 128, 256)}
        assert image.getchannel("A").getpixel((0, 0)) == 0


def test_ico_padding_respects_resize_box(make_image):
    src = make_image(size=(64, 16))
    with Image.open(engine.convert(src, "ico", {"resize": "24x8"}).output) as image:
        assert image.size == (8, 8)


@pytest.mark.parametrize("target", ["avif", "tga", "jp2", "j2k"])
def test_encoders_keep_png_transparent_color(tmp_path, target):
    src = tmp_path / "input.png"
    Image.new("RGB", (32, 32), "red").save(src, transparency=(255, 0, 0))
    with Image.open(engine.convert(src, target).output) as image:
        assert image.getchannel("A").getextrema() == (0, 0)


def test_cmyk_to_j2k_keeps_color(make_image):
    src = make_image("input.jpg", size=(16, 16), mode="CMYK", color=(0, 255, 255, 0))
    with Image.open(engine.convert(src, "j2k").output) as image:
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == (255, 0, 0)


def test_webp_source(make_image):
    assert engine.convert(make_image("in.webp"), "png").output.suffix == ".png"


@pytest.mark.parametrize("target", [*PIL_NAMES, "webp"])
def test_jp2_source(make_image, tmp_path, target):
    out = engine.convert(make_image("in.jp2"), target, out_dir=tmp_path / "out").output
    with Image.open(out) as im:
        assert im.size == (8, 8)


def test_rgba_to_jpg_flattens_on_white(make_image):
    src = make_image("in.png", mode="RGBA", color=(0, 0, 0, 0))
    with Image.open(engine.convert(src, "jpg").output) as im:
        pixel = im.convert("RGB").getpixel((0, 0))
    assert isinstance(pixel, tuple)
    assert all(c > 245 for c in pixel)


MODE_SAMPLES = [
    # (file name, Pillow mode, fill)
    ("grey16.png", "I;16", 20000),
    ("grey32.tiff", "I", 20000),
    ("float.tiff", "F", 20000.0),
    ("print.jpg", "CMYK", (0, 0, 0, 128)),
    ("la.png", "LA", (100, 255)),
    ("bw.png", "1", 1),
]


@pytest.mark.parametrize("target", sorted(ImageConverter.targets))
@pytest.mark.parametrize(("name", "mode", "fill"), MODE_SAMPLES)
def test_every_mode_converts_to_every_target(make_image, tmp_path, name, mode, fill, target):
    src = make_image(name, mode=mode, color=fill)
    out = engine.convert(src, target, out_dir=tmp_path / "out").output
    with Image.open(out) as im:
        assert im.size == (8, 8)


def test_16_bit_grey_keeps_its_tone(make_image):
    src = make_image("grey16.png", mode="I;16", color=20000)  # about 30% grey
    with Image.open(engine.convert(src, "jpg").output) as im:
        value = im.convert("L").getpixel((0, 0))
    assert isinstance(value, int)
    assert 60 < value < 100


def test_palette_gif_to_jpg(make_image):
    assert engine.convert(make_image("in.gif", mode="P", color=1), "jpg").output.exists()


@pytest.mark.parametrize("target", ["jpg", "avif", "heic"])
def test_quality_changes_size(tmp_path, target):
    if target == "heic":
        pytest.importorskip("pillow_heif")
    src = tmp_path / "in.png"
    pixels = bytes((i ^ (i >> 3) ^ (i >> 7)) & 255 for i in range(64 * 64 * 3))
    Image.frombytes("RGB", (64, 64), pixels).save(src)
    low = engine.convert(src, target, {"quality": 10}, out_dir=tmp_path / "a").output
    high = engine.convert(src, target, {"quality": 95}, out_dir=tmp_path / "b").output
    assert low.stat().st_size < high.stat().st_size


def test_quality_rejected_for_png(make_image):
    with pytest.raises(errors.InvalidOptionsError) as exc:
        engine.convert(make_image("in.jpg"), "png", {"quality": 50})
    assert exc.value.errors[0]["loc"] == ("quality",)


@pytest.mark.parametrize(("box", "size"), [("4x4", (2, 4)), ("100x100", (8, 16))])
def test_resize_fits_never_upscales(make_image, box, size):
    src = make_image("in.png", size=(8, 16))
    with Image.open(engine.convert(src, "bmp", {"resize": box}).output) as im:
        assert im.size == size


def test_strip_metadata_default_and_keep(make_image, tmp_path):
    src = make_image("in.jpg", exif={0x010E: "hi"})
    stripped = engine.convert(src, "jpg", out_dir=tmp_path / "a").output
    kept = engine.convert(src, "jpg", {"strip-metadata": False}, out_dir=tmp_path / "b").output
    with Image.open(stripped) as a, Image.open(kept) as b:
        assert 0x010E not in a.getexif()
        assert b.getexif()[0x010E] == "hi"


@pytest.mark.parametrize(("source", "target"), [("jpg", "jpg"), ("gif", "gif"), ("jp2", "jpg")])
def test_strip_metadata_drops_comment(tmp_path, source, target):
    src = tmp_path / f"in.{source}"
    Image.new("RGB", (8, 8)).save(src, comment=b"private")
    stripped = engine.convert(src, target, out_dir=tmp_path / "a").output
    kept = engine.convert(src, target, {"strip_metadata": False}, out_dir=tmp_path / "b").output
    with Image.open(stripped) as a, Image.open(kept) as b:
        assert "comment" not in a.info
        assert b.info["comment"] == b"private"


def test_exif_orientation_applied(make_image):
    src = make_image("in.jpg", size=(4, 2), exif={0x0112: 6})
    with Image.open(engine.convert(src, "png").output) as im:
        assert im.size == (2, 4)


def test_kept_exif_does_not_rotate_twice(make_image):
    src = make_image("in.jpg", size=(4, 2), exif={0x0112: 6, 0x010E: "hi"})
    out = engine.convert(src, "jpg", {"strip_metadata": False}, out_dir=src.parent / "o").output
    with Image.open(out) as im:
        assert im.size == (2, 4)
        assert im.getexif().get(0x0112, 1) == 1
        assert im.getexif()[0x010E] == "hi"


@pytest.mark.parametrize(("target", "frames"), [("gif", 3), ("png", 1)])
def test_animation(make_image, target, frames, tmp_path):
    src = make_image("anim.gif", frames=3)
    with Image.open(engine.convert(src, target, out_dir=tmp_path / "o").output) as im:
        assert getattr(im, "n_frames", 1) == frames


def test_decompression_bomb(make_image, use_core_settings):
    use_core_settings(CoreSettings(max_image_pixels=10))
    with pytest.raises(errors.InputTooLargeError):
        engine.convert(make_image("in.png"), "jpg")


def test_corrupt_png(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)
    with pytest.raises(errors.InvalidInputError):
        engine.convert(p, "jpg")


def test_unavailable_without_pillow(monkeypatch):
    import convertly_core.framework.requirements as req

    monkeypatch.setattr(req.importlib.util, "find_spec", lambda _name, _package=None: None)
    clear_cache()
    [u] = [
        u
        for u in registry.unavailable()
        if u.converter == "image" and u.source == "png" and u.target == "jpg"
    ]
    assert u.reason == "Pillow not installed (install: make install-cli, or uv sync in src/backend)"


def _with_profile(path, mode="RGB"):
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new(mode, (8, 8), (200, 30, 30)).save(path, icc_profile=profile)
    return profile


@pytest.mark.parametrize("target", ["png", "jpg", "tiff"])
def test_colour_profile_kept_by_default(tmp_path, target):
    src = tmp_path / "p3.png"
    profile = _with_profile(src)
    out = engine.convert(src, target, out_dir=tmp_path / "o").output
    with Image.open(out) as im:
        assert im.info.get("icc_profile") == profile


def test_profile_dropped_when_colour_space_changes(tmp_path):
    from PIL import ImageCms

    src = tmp_path / "print.jpg"
    cmyk = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()  # stand-in
    Image.new("CMYK", (8, 8), (0, 0, 0, 128)).save(src, icc_profile=cmyk)
    with Image.open(engine.convert(src, "png").output) as im:
        assert im.mode == "RGB"
        assert "icc_profile" not in im.info


def test_gif_keeps_frame_timing_and_play_once(tmp_path):
    src = tmp_path / "anim.gif"
    frames = [Image.new("RGB", (8, 8), c) for c in ("red", "green", "blue")]
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=[100, 500, 200])
    out = engine.convert(src, "gif", out_dir=tmp_path / "o").output
    with Image.open(out) as im:
        durations = []
        for i in range(getattr(im, "n_frames", 1)):
            im.seek(i)
            durations.append(im.info["duration"])
        assert durations == [100, 500, 200]
        assert "loop" not in im.info


def test_reports_decode_and_encode_progress(make_image, tmp_path):
    seen = []
    engine.convert(make_image("in.png"), "jpg", out_dir=tmp_path / "out", progress=seen.append)
    assert [(p.stage, p.fraction) for p in seen] == [
        ("start", 0.0),
        ("decode", 0.1),
        ("encode", 0.5),
        ("done", 1.0),
    ]


@pytest.mark.parametrize("target", ["png", "bmp", "gif", "jpg"])
def test_ycbcr_tiff_keeps_its_colour(tmp_path, target):
    src = tmp_path / "a.tiff"
    Image.new("RGB", (8, 8), (200, 40, 40)).convert("YCbCr").save(src)
    with Image.open(engine.convert(src, target).output) as im:
        pixel = im.convert("RGB").getpixel((4, 4))
    assert isinstance(pixel, tuple)
    assert all(abs(a - b) <= 6 for a, b in zip(pixel, (200, 40, 40), strict=True))


def test_float_tiff_from_0_to_1_is_not_black(tmp_path):
    src = tmp_path / "a.tiff"
    Image.new("F", (8, 8), 0.5).save(src)
    with Image.open(engine.convert(src, "png").output) as im:
        assert im.getpixel((4, 4)) in (127, 128)
