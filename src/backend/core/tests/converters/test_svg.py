import gzip
from threading import Event

import pytest

from convertly_core import convert, errors
from convertly_core.core_settings import CoreSettings
from convertly_core.framework.cancel import cancel_scope
from convertly_core.framework.requirements import CAIROSVG

if (reason := CAIROSVG.missing_reason()) is not None:
    pytest.skip(reason, allow_module_level=True)

Image = pytest.importorskip("PIL.Image")
pytest.importorskip("numpy")

_LOGO = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">
    <circle cx="40" cy="20" r="15" fill="red"/>
</svg>"""


@pytest.fixture
def logo(tmp_path):
    src = tmp_path / "logo.svg"
    src.write_bytes(_LOGO)
    return src


@pytest.mark.parametrize(
    ("options", "size"),
    [
        ({"width": 200}, (200, 100)),
        ({"height": 30}, (60, 30)),
        ({"scale": 1.5}, (120, 60)),
        ({"width": 100, "height": 100}, (100, 100)),
    ],
)
def test_logo_size_and_transparency(logo, tmp_path, options, size):
    with Image.open(convert(logo, "png", options, out_dir=tmp_path).output) as image:
        assert image.size == size
        assert image.getchannel("A").getpixel((0, 0)) == 0
        assert image.getpixel((image.width // 2, image.height // 2)) == (255, 0, 0, 255)


def test_svgz_webp(tmp_path):
    src = tmp_path / "logo.svgz"
    src.write_bytes(gzip.compress(_LOGO))
    with Image.open(convert(src, "webp", out_dir=tmp_path).output) as image:
        assert image.format == "WEBP"
        assert image.size == (80, 40)
        assert image.getchannel("A").getpixel((0, 0)) == 0


@pytest.mark.parametrize(("options", "expected"), [({}, 255), ({"background": "#000"}, 0)])
def test_jpeg_background(logo, tmp_path, options, expected):
    with Image.open(convert(logo, "jpg", options, out_dir=tmp_path).output) as image:
        assert image.getpixel((0, 0)) == (expected,) * 3


def test_pdf_keeps_vector_paths(logo, tmp_path):
    pikepdf = pytest.importorskip("pikepdf")

    path = convert(logo, "pdf", {"width": 160}, out_dir=tmp_path).output
    with pikepdf.open(path) as pdf:
        (page,) = pdf.pages
        assert list(page.mediabox) == [0, 0, 120, 60]  # 96 CSS pixels per inch
        assert not page.get_images()
        assert b" c" in page.Contents.read_bytes()  # cubic curves


def test_external_resources_are_never_opened(logo, tmp_path, monkeypatch):
    # Patch the renderer directly. A monkeypatch in the parent cannot observe child I/O.
    from convertly_core.converters.svg import SvgConverter
    from convertly_core.converters.svg_render import render

    def forbidden(*_args, **_kwargs):
        pytest.fail("CairoSVG tried to fetch an external resource")

    monkeypatch.setattr("cairosvg.url.urlopen", forbidden)
    local = tmp_path / "private.png"
    Image.new("RGB", (4, 4), "red").save(local)
    logo.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">
        <style>@import url(https://example.invalid/style.css);</style>
        <image href="{local.as_uri()}" width="20" height="20"/>
        <image href="https://example.invalid/image.png" width="20" height="20"/>
    </svg>""")
    out = tmp_path / "render.png"
    render(logo, out, 5000, SvgConverter())
    with Image.open(out) as image:
        assert image.getbbox() is None


def test_scale_excludes_size(logo, tmp_path):
    with pytest.raises(errors.InvalidOptionsError):
        convert(logo, "png", {"width": 120, "scale": 2}, out_dir=tmp_path)


def test_raster_pixel_limit(logo, tmp_path, use_core_settings):
    use_core_settings(CoreSettings(max_image_pixels=5000))
    with pytest.raises(errors.InputTooLargeError):
        convert(logo, "png", {"scale": 2}, out_dir=tmp_path)


@pytest.mark.parametrize("data", [gzip.compress(b"<html/>"), b"\x1f\x8b"])
def test_invalid_svgz(tmp_path, data):
    src = tmp_path / "bad.svgz"
    src.write_bytes(data)
    with pytest.raises(errors.InvalidInputError):
        convert(src, "png", out_dir=tmp_path)


def test_svgz_expansion_limit(tmp_path, use_core_settings):
    src = tmp_path / "big.svgz"
    src.write_bytes(gzip.compress(_LOGO + b" " * 2048))
    use_core_settings(CoreSettings(max_input_size=1024))
    with pytest.raises(errors.InputTooLargeError):
        convert(src, "png", out_dir=tmp_path)


@pytest.fixture
def repeated_path(logo):
    # Reusing a path multiplies drawing work without increasing the canvas size.
    path = "M0 0 " + "L1 2 L3 4 " * 500
    refs = '<use href="#path"/>' * 100
    logo.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">
        <defs><path id="path" d="{path}"/></defs>{refs}
    </svg>""")
    return logo


@pytest.mark.parametrize("target", ["png", "pdf"])
def test_render_timeout_on_small_canvas(repeated_path, target, use_core_settings):
    use_core_settings(CoreSettings(tool_timeout_seconds=0.1))
    with pytest.raises(errors.ToolTimeoutError):
        convert(repeated_path, target)
    assert not repeated_path.with_suffix(f".{target}").exists()


def test_cancel_stops_render_before_it_writes_output(repeated_path, tmp_path):
    from convertly_core.converters.svg import SvgConverter

    cancelled = Event()
    with cancel_scope(cancelled.is_set), pytest.raises(errors.ConversionCancelledError):
        SvgConverter().run(
            repeated_path, "svg", "png", tmp_path, progress=lambda _: cancelled.set()
        )
    assert not (tmp_path / "out.png").exists()


def test_invalid_render_is_an_input_error(logo):
    logo.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    with pytest.raises(errors.InvalidInputError, match="Cannot render"):
        convert(logo, "png")
