import zipfile

import pytest

from convertly_core.errors import InvalidInputError
from convertly_core.formats import (
    CATEGORIES,
    CATEGORY_LABELS,
    FORMATS,
    detect_format,
    normalize_format,
)
from convertly_core.framework.catalog import format_names


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("JPEG", "jpg"),
        (" jpg ", "jpg"),
        ("tif", "tiff"),
        ("htm", "html"),
        ("markdown", "md"),
        ("PNG", "png"),
    ],
)
def test_normalize(raw, expected):
    assert normalize_format(raw) == expected


def test_normalize_unknown():
    with pytest.raises(ValueError, match="Unknown format 'xyz'"):
        normalize_format("xyz")


HEADS = [
    ("png", b"\x89PNG\r\n\x1a\n"),
    ("jpg", b"\xff\xd8\xff\xe0"),
    ("gif", b"GIF89a"),
    ("gif", b"GIF87a"),
    ("bmp", b"BM"),
    ("tiff", b"II*\x00"),
    ("tiff", b"MM\x00*"),
    ("webp", b"RIFF\x00\x00\x00\x00WEBPVP8 "),
    ("wav", b"RIFF\x00\x00\x00\x00WAVEfmt "),
    ("pdf", b"%PDF-1.7"),
    ("mp4", b"\x00\x00\x00\x18ftypmp42"),
    ("webm", b"\x1a\x45\xdf\xa3\x42\x82\x84webm"),
    ("mkv", b"\x1a\x45\xdf\xa3\x42\x82\x88matroska"),
    ("mp3", b"ID3\x04"),
    ("mp3", b"\xff\xfb\x90"),
    ("ogg", b"OggS"),
    ("flac", b"fLaC"),
]


@pytest.mark.parametrize(("fmt", "head"), HEADS)
def test_detect_binary(tmp_path, fmt, head):
    p = tmp_path / "file.bin"
    p.write_bytes(head + b"\x00" * 64)
    assert detect_format(p) == fmt


@pytest.mark.parametrize(
    ("fmt", "member", "content"),
    [
        ("docx", "word/document.xml", "<w/>"),
        ("xlsx", "xl/workbook.xml", "<x/>"),
        ("odt", "mimetype", "application/vnd.oasis.opendocument.text"),
    ],
)
def test_detect_zip_based(tmp_path, fmt, member, content):
    p = tmp_path / "file.bin"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(member, content)
    assert detect_format(p) == fmt


def test_content_beats_extension(tmp_path):
    p = tmp_path / "photo.JPEG"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    assert detect_format(p) == "png"


def test_text_starting_with_bm_is_not_bmp(tmp_path):
    p = tmp_path / "cars.txt"
    p.write_bytes(b"BMW and Audi are cars.")
    assert detect_format(p) == "txt"


@pytest.mark.parametrize(
    ("name", "data", "fmt"),
    [
        ("t.csv", b"a,b\n1,2\n", "csv"),
        ("t.json", b'{"a": 1}', "json"),
        ("t.MD", b"# hi", "md"),
        ("t.htm", b"<p>x</p>", "html"),
        ("t.txt", b"hello", "txt"),
        ("t.srt", b"1\r\n00:00:01,000 --> 00:00:02,500\r\nHi\r\n", "srt"),
        ("t.vtt", b"WEBVTT\n\n00:01.000 --> 00:02.500\nHi\n", "vtt"),
        ("t.ass", b"[Script Info]\nTitle: x\n\n[V4+ Styles]\n", "ass"),
        ("t.ssa", b"\xef\xbb\xbf[Script Info]\n\n[V4 Styles]\n", "ssa"),
        ("t.sub", b"{1}{1}25\n{25}{50}Hi\n", "sub"),
        ("cyrillic.srt", "1\n00:00:01,000 --> 00:00:02,000\nЖизнь\n".encode("cp1251"), "srt"),
    ],
)
def test_detect_text(tmp_path, name, data, fmt):
    p = tmp_path / name
    p.write_bytes(data)
    assert detect_format(p) == fmt


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("bad.json", b"{not json"),
        ("bad.txt", b"\xc3\x28\xa0"),
        ("cp1251.json", '"Жизнь"'.encode("cp1251")),
        ("x.xyz", b"hello"),
        ("empty.png", b""),
        ("no-timing.srt", b"1\nHi\n"),
        ("no-header.vtt", b"00:01.000 --> 00:02.500\nHi\n"),
        ("ssa-styles.ass", b"[Script Info]\n\n[V4 Styles]\n"),
        ("ass-styles.ssa", b"[Script Info]\n\n[V4+ Styles]\n"),
        ("no-styles.ass", b"[Script Info]\nTitle: x\n"),
        ("srt.sub", b"1\n00:00:01,000 --> 00:00:02,000\nHi\n"),
    ],
)
def test_detect_rejects(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    with pytest.raises(InvalidInputError):
        detect_format(p)


def test_plain_zip_detected_as_zip(tmp_path):
    """A zip that is not a docx/xlsx/odt is detected as 'zip', not rejected."""
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("readme.txt", "x")
    assert detect_format(p) == "zip"


def test_compressed_flags():
    assert FORMATS["png"].compressed
    assert not FORMATS["csv"].compressed
    assert not FORMATS["wav"].compressed


@pytest.mark.parametrize(
    ("name", "data", "fmt"),
    [
        ("bom.json", b'\xef\xbb\xbf{"a": 1}', "json"),
        ("bom.csv", b"\xef\xbb\xbfa,b\n1,2\n", "csv"),
        ("utf16.txt", "hello".encode("utf-16"), "txt"),
        ("utf16be.txt", b"\xfe\xff" + "hi".encode("utf-16-be"), "txt"),
        ("utf32.json", '{"a": 1}'.encode("utf-32"), "json"),
    ],
)
def test_text_with_byte_order_marks(tmp_path, name, data, fmt):
    p = tmp_path / name
    p.write_bytes(data)
    assert detect_format(p) == fmt


def _ftyp(major: bytes, *compatible: bytes) -> bytes:
    body = major + b"\x00\x00\x00\x00" + b"".join(compatible)
    return (8 + len(body)).to_bytes(4, "big") + b"ftyp" + body + b"\x00" * 32


@pytest.mark.parametrize(
    "head",
    [
        _ftyp(b"isom", b"isom", b"iso2", b"avc1", b"mp41"),
        _ftyp(b"mp42", b"mp42", b"isom"),
        _ftyp(b"XAVC", b"XAVC", b"mp42", b"iso2"),  # unknown camera brand, MP4-compatible
    ],
)
def test_mp4_by_brand(tmp_path, head):
    p = tmp_path / "v.bin"
    p.write_bytes(head)
    assert detect_format(p) == "mp4"


@pytest.mark.parametrize(
    "head",
    [
        _ftyp(b"avif", b"avif", b"mif1", b"miaf"),
        _ftyp(b"heic", b"mif1", b"heic"),
        _ftyp(b"M4A ", b"M4A ", b"mp42", b"isom"),
        _ftyp(b"qt  ", b"qt  "),
    ],
)
def test_other_iso_media_is_not_mp4(tmp_path, head):
    p = tmp_path / "x.bin"
    p.write_bytes(head)
    with pytest.raises(InvalidInputError):  # not mp4; their own formats arrive in #24 / #34 / #33
        detect_format(p)


def test_every_format_has_a_category():
    assert all(cls.category in CATEGORIES for cls in FORMATS.values())


@pytest.mark.parametrize(
    ("fmt", "category"),
    [
        ("png", "image"),
        ("webp", "image"),
        ("mp4", "video"),
        ("mkv", "video"),
        ("mp3", "audio"),
        ("ogg", "audio"),
        ("flac", "audio"),
        ("pdf", "document"),
        ("docx", "document"),
        ("csv", "text"),
        ("html", "text"),
    ],
)
def test_category_of(fmt, category):
    assert FORMATS[fmt].category == category


def test_no_category_is_a_format_name():
    assert not CATEGORIES.keys() & format_names().keys()


def test_detect_without_text_check_reads_only_the_head(tmp_path, monkeypatch):
    from pathlib import Path

    p = tmp_path / "deep.json"
    p.write_text("[" * 100_000)
    with pytest.raises(InvalidInputError):
        detect_format(p)

    def no_full_read(_self):
        raise AssertionError("must not read the whole file")

    monkeypatch.setattr(Path, "read_bytes", no_full_read)
    assert detect_format(p, check_text=False) == "json"


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("png", "PNG"),
        ("jpg", "JPEG"),
        ("webp", "WebP"),
        ("webm", "WebM"),
        ("ogg", "Ogg"),
        ("md", "Markdown"),
        ("pdf", "PDF"),
    ],
)
def test_format_labels(name, label):
    assert FORMATS[name].label == label


def test_every_format_has_a_label():
    assert all(fmt.label for fmt in FORMATS.values())


def test_category_labels():
    assert list(CATEGORY_LABELS) == list(CATEGORIES)
    assert CATEGORY_LABELS == {
        "image": "Image",
        "audio": "Audio",
        "video": "Video",
        "document": "Document",
        "archive": "Archive",
        "text": "Text",
    }
