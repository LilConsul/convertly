import zipfile

import pytest

from convertly_core.errors import InvalidInput
from convertly_core.formats import FORMATS, detect_format, normalize_format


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
        ("x.xyz", b"hello"),
        ("empty.png", b""),
    ],
)
def test_detect_rejects(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    with pytest.raises(InvalidInput):
        detect_format(p)


def test_unknown_zip_rejected(tmp_path):
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("readme.txt", "x")
    with pytest.raises(InvalidInput):
        detect_format(p)


def test_compressed_flags():
    assert FORMATS["png"].compressed and not FORMATS["csv"].compressed
    assert not FORMATS["wav"].compressed
