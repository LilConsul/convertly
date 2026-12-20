from io import BytesIO
from zipfile import ZipFile

import pytest

from convertly_core import (
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    PasswordRequired,
    WrongPassword,
    convert,
)
from convertly_core.converters.image import ImageConverter
from convertly_core.converters.pdf import pdf_to_image
from convertly_core.core_settings import CoreSettings

pikepdf = pytest.importorskip("pikepdf")
Image = pytest.importorskip("PIL.Image")
ImageOps = pytest.importorskip("PIL.ImageOps")

EXIF_ORIENTATION = 0x0112
EXIF_X_RESOLUTION, EXIF_Y_RESOLUTION, EXIF_RESOLUTION_UNIT = 0x011A, 0x011B, 0x0128


@pytest.fixture
def document(tmp_path):
    src = tmp_path / "pages.pdf"
    with pikepdf.Pdf.new() as pdf:
        for width in (72, 144, 288):
            pdf.add_blank_page(page_size=(width, 72))
        pdf.save(src)
    return src


def test_png_pages(document):
    with ZipFile(convert(document, "png").output) as archive:
        assert len(archive.namelist()) == 3
        for width, name in zip((150, 300, 600), archive.namelist(), strict=True):
            with archive.open(name) as file, Image.open(file) as image:
                assert image.format == "PNG"
                assert image.size == (width, 150)
    with Image.open(convert(document, "png", {"pages": "2", "dpi": 72}).output) as image:
        assert image.size == (144, 72)


@pytest.mark.parametrize("target", ["jpg", "webp"])
def test_single_page(document, target):
    with Image.open(convert(document, target, {"pages": "1"}).output) as image:
        assert image.format == {"jpg": "JPEG", "webp": "WEBP"}[target]


def test_page_names_sort_in_page_order(tmp_path):
    src = tmp_path / "ten.pdf"
    with pikepdf.Pdf.new() as pdf:
        for _ in range(10):
            pdf.add_blank_page(page_size=(72, 72))
        pdf.save(src)
    with ZipFile(convert(src, "png", {"dpi": 10}).output) as archive:
        assert archive.namelist() == [f"page-{n:02}.png" for n in range(1, 11)]


def test_tiff_selection(document):
    result = convert(document, "tiff", {"pages": "1-2,3"})
    with Image.open(result.output) as image:
        assert getattr(image, "n_frames", 1) == 3
        image.seek(2)
        assert image.size == (600, 150)
        assert image.info["compression"] == "tiff_adobe_deflate"


def test_range_checked_against_document_before_expansion(document):
    with pytest.raises(InvalidOptionsError):
        convert(document, "png", {"pages": "1-1000000000"})


def test_encrypted_pages(document):
    locked = document.with_name("locked.pdf")
    with pikepdf.Pdf.open(document) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(owner="owner", user="secret"))
    with pytest.raises(PasswordRequired):
        convert(locked, "png")
    with pytest.raises(WrongPassword):
        convert(locked, "png", {"password": "other"})
    result = convert(locked, "png", {"password": "secret", "pages": "2"})
    with Image.open(result.output) as image:
        assert image.width == 300


@pytest.mark.parametrize("source", sorted(ImageConverter.sources))
def test_image_to_pdf(tmp_path, make_psd, source):
    if source == "psd":
        src = make_psd
    else:
        src = tmp_path / f"image.{source}"
        mode = {"pbm": "1", "pgm": "L"}.get(source, "RGB")
        Image.new(mode, (96, 48)).save(src)
    with pikepdf.Pdf.open(convert(src, "pdf", {"strip_metadata": False}).output) as pdf:
        assert len(pdf.pages) == 1
        if source == "jpg":
            (image,) = pdf.pages[0].get_images().values()
            assert image.read_raw_bytes() == src.read_bytes()


def test_jpeg_2000_in_any_colour_space(tmp_path):
    src = tmp_path / "scan.jp2"
    Image.new("CMYK", (16, 16), (0, 255, 255, 0)).save(src)  # img2pdf embeds only sRGB or grey
    pdf = convert(src, "pdf", {"strip_metadata": False}).output
    with Image.open(convert(pdf, "png", name="page.png").output) as page:
        assert page.convert("RGB").getpixel((page.width // 2, page.height // 2)) == (255, 0, 0)


def test_strip_metadata_from_jpeg(tmp_path):
    src = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif.update({EXIF_ORIENTATION: 6, EXIF_X_RESOLUTION: 200, EXIF_Y_RESOLUTION: 200})
    exif[EXIF_RESOLUTION_UNIT] = 2  # inches
    Image.new("RGB", (96, 48), "red").save(src, exif=exif, comment=b"private", xmp=b"<xmp/>")
    with pikepdf.Pdf.open(convert(src, "pdf").output) as pdf:
        page = pdf.pages[0]
        (embedded,) = page.get_images().values()
        assert embedded.Filter == "/DCTDecode"
        assert page.Rotate == 90
        # 96 x 48 px at the EXIF's 200 DPI, not at img2pdf's 96 DPI default
        assert tuple(map(float, page.MediaBox))[2:] == pytest.approx((34.56, 17.28))
        data = embedded.read_raw_bytes()
    for metadata in (b"Exif", b"private", b"<xmp/>"):
        assert metadata not in data
    with Image.open(src) as source, Image.open(BytesIO(data)) as copy:
        assert copy.tobytes() == source.tobytes()


@pytest.mark.parametrize("orientation", range(1, 9))
def test_jpeg_orientation(tmp_path, orientation):
    src = tmp_path / "photo.jpg"
    stored = Image.new("RGB", (96, 48), "red")
    stored.paste((0, 0, 255), (0, 0, 48, 24))
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = orientation
    stored.save(src, exif=exif, dpi=(72, 72))
    pdf = convert(src, "pdf").output
    with pikepdf.Pdf.open(pdf) as document:
        (embedded,) = document.pages[0].get_images().values()
        assert (embedded.Filter == "/DCTDecode") == (orientation in {1, 3, 6, 8})
    with Image.open(src) as image:
        upright = ImageOps.exif_transpose(image)
    with Image.open(convert(pdf, "png", {"dpi": 72}, name="page.png").output) as page:
        assert page.size == upright.size
        assert _blue_quarters(page) == _blue_quarters(upright)


def _blue_quarters(image):
    w, h = image.size
    centres = [(x, y) for y in (h // 4, 3 * h // 4) for x in (w // 4, 3 * w // 4)]
    return [image.convert("RGB").getpixel(xy)[2] > 128 for xy in centres]


@pytest.mark.parametrize(
    ("name", "dpi", "page"),
    [("scan.tiff", None, (30, 15)), ("photo.jpg", 1, (30, 15)), ("scan.tiff", 72, (40, 20))],
)
def test_placeholder_dpi_ignored(tmp_path, name, dpi, page):
    src = tmp_path / name
    image = Image.new("RGB", (40, 20))
    if dpi:
        image.save(src, dpi=(dpi, dpi))
    else:
        image.save(src)  # Pillow's own TIFF without a DPI reads back as 1 DPI
    with pikepdf.Pdf.open(convert(src, "pdf").output) as pdf:
        assert tuple(map(float, pdf.pages[0].MediaBox))[2:] == pytest.approx(page)


@pytest.mark.parametrize(
    ("size", "expected"), [("fit", (108, 72)), ("a4", (595.28, 841.89)), ("letter", (612, 792))]
)
def test_layout(tmp_path, size, expected):
    src = tmp_path / "image.png"
    Image.new("RGB", (96, 48)).save(src, dpi=(96, 96))
    result = convert(src, "pdf", {"page_size": size, "margin": 18})
    with pikepdf.Pdf.open(result.output) as pdf:
        page = pdf.pages[0]
        assert tuple(map(float, page.MediaBox)) == pytest.approx((0, 0, *expected), abs=0.01)
        (matrix,) = (args for args, op in pikepdf.parse_content_stream(page) if str(op) == "cm")
        width, _, _, height, x, y = map(float, matrix)
        assert x == pytest.approx(18)
        assert width == pytest.approx(expected[0] - 36, abs=0.01)
        assert height == pytest.approx(width / 2, abs=0.01)
        assert y == pytest.approx((expected[1] - height) / 2, abs=0.01)


def test_first_frame_only(tmp_path):
    src = tmp_path / "frames.gif"
    Image.new("RGB", (96, 48)).save(
        src, save_all=True, append_images=[Image.new("RGB", (96, 48), "red")]
    )
    with pikepdf.Pdf.open(convert(src, "pdf").output) as pdf:
        assert len(pdf.pages) == 1


@pytest.fixture
def mpo(tmp_path):
    src = tmp_path / "phone.jpg"
    Image.new("RGB", (96, 48), "red").save(
        src, "MPO", save_all=True, append_images=[Image.new("RGB", (96, 48), "blue")]
    )
    with Image.open(src) as image:
        assert image.format == "MPO"
    return src


def test_mpo_first_jpeg_passes_through(mpo):
    with pikepdf.Pdf.open(convert(mpo, "pdf", {"strip_metadata": False}).output) as pdf:
        assert len(pdf.pages) == 1
        (embedded,) = pdf.pages[0].get_images().values()
        assert embedded.Filter == "/DCTDecode"
        assert mpo.read_bytes().startswith(embedded.read_raw_bytes())


def test_strip_metadata_keeps_first_mpo_frame(mpo):
    with pikepdf.Pdf.open(convert(mpo, "pdf").output) as pdf:
        (embedded,) = pdf.pages[0].get_images().values()
        data = embedded.read_raw_bytes()
    with Image.open(mpo) as source, Image.open(BytesIO(data)) as copy:
        assert copy.format == "JPEG"  # the MPO index is gone
        assert copy.tobytes() == source.tobytes()


@pytest.mark.parametrize(("mode", "profile_kept"), [("RGB", True), ("CMYK", False)])
def test_profile_dropped_when_colour_space_changes(tmp_path, mode, profile_kept):
    from PIL import ImageCms

    src = tmp_path / "scan.tiff"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()  # stand-in
    Image.new(mode, (8, 8)).save(src, icc_profile=profile)
    with pikepdf.Pdf.open(convert(src, "pdf").output) as pdf:
        (embedded,) = pdf.pages[0].get_images().values()
        assert (embedded.ColorSpace != "/DeviceRGB") == profile_kept


def test_pixel_limit_before_render(document):
    with pytest.raises(InputTooLargeError):
        convert(document, "png", {"dpi": 20000})


def test_total_pixel_limit(tmp_path, use_core_settings):
    src = tmp_path / "six.pdf"
    with pikepdf.Pdf.new() as pdf:
        for _ in range(6):
            pdf.add_blank_page(page_size=(72, 72))
        pdf.save(src)
    use_core_settings(CoreSettings(max_image_pixels=72 * 72))
    convert(src, "tiff", {"dpi": 72, "pages": "1-5"}, overwrite=True)
    with pytest.raises(InputTooLargeError, match="selected pages"):
        convert(src, "tiff", {"dpi": 72}, overwrite=True)


def test_pages_are_encoded_outside_the_pdfium_lock(document, monkeypatch):
    held = []
    encode = pdf_to_image._encode

    def watched(frames, *args):
        def watch():
            for frame in frames:
                held.append(pdf_to_image._PDFIUM.locked())
                yield frame

        return encode(watch(), *args)

    monkeypatch.setattr(pdf_to_image, "_encode", watched)
    convert(document, "png")
    assert held == [False, False, False]


def test_margins_must_leave_space(tmp_path):
    src = tmp_path / "input.jpg"
    Image.new("RGB", (72, 72)).save(src)
    with pytest.raises(InvalidOptionsError):
        convert(src, "pdf", {"page_size": "letter", "margin": 306})


def test_page_smaller_than_pdf_allows(tmp_path):
    src = tmp_path / "icon.png"
    Image.new("RGB", (10, 10)).save(src, dpi=(300, 300))  # 2.4 points wide
    with pytest.raises(InvalidInputError, match=r"icon\.png makes a page smaller than PDF"):
        convert(src, "pdf")
    assert convert(src, "pdf", {"page_size": "a4"}).output.exists()


def test_img2pdf_errors_are_invalid_input(tmp_path, monkeypatch):
    img2pdf = pytest.importorskip("img2pdf")

    def reject(*_args, **_kwargs):
        raise img2pdf.ImageOpenError("cannot read input image")

    monkeypatch.setattr(img2pdf, "convert", reject)
    src = tmp_path / "image.png"
    Image.new("RGB", (16, 16)).save(src)
    with pytest.raises(InvalidInputError, match=r"image\.png cannot be placed in a PDF"):
        convert(src, "pdf")


def test_render_image_content(tmp_path):
    src = tmp_path / "input.png"
    Image.new("RGB", (96, 48), "red").save(src)
    pdf = convert(src, "pdf").output
    with Image.open(convert(pdf, "png", {"dpi": 96}, name="rendered.png").output) as image:
        assert image.size == (96, 48)
        assert image.getpixel((48, 24)) == (255, 0, 0)
