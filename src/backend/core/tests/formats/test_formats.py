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
        ("MPG", "mpeg"),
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
    ("avi", b"RIFF\x00\x00\x00\x00AVI LIST"),
    ("flv", b"FLV\x01"),
    ("wmv", bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C")),
    ("mpeg", b"\x00\x00\x01\xba"),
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
    ("fmt", "brand"),
    [
        ("mov", b"qt  "),
        ("m4v", b"M4V "),
        ("m4v", b"M4VH"),
        ("m4v", b"M4VP"),
        ("3gp", b"3gp4"),
        ("3gp", b"3gp5"),
        ("3gp", b"3gp6"),
        ("3gp", b"3g2a"),
        ("m4a", b"M4A "),
    ],
)
def test_iso_media_by_major_brand(tmp_path, fmt, brand):
    p = tmp_path / "v.bin"
    p.write_bytes(_ftyp(brand, brand, b"mp42", b"isom"))  # often mp4-compatible as well
    assert detect_format(p) == fmt


def test_m4v_among_the_compatible_brands_stays_mp4(tmp_path):
    p = tmp_path / "v.bin"
    p.write_bytes(_ftyp(b"mp42", b"M4V ", b"mp42", b"isom"))
    assert detect_format(p) == "mp4"


@pytest.mark.parametrize("box", [b"moov", b"mdat", b"wide"])
def test_old_mov_without_ftyp(tmp_path, box):
    p = tmp_path / "v.bin"
    p.write_bytes(b"\x00\x00\x00\x08" + box + b"\x00" * 64)
    assert detect_format(p) == "mov"


def test_text_with_a_box_name_is_not_mov(tmp_path):
    p = tmp_path / "t.txt"
    p.write_bytes(b"the wide road")
    assert detect_format(p) == "txt"


def _ts(steps: int) -> bytes:
    return (b"\x47" + b"\x00" * 187) * steps


def test_ts_by_its_sync_bytes(tmp_path):
    p = tmp_path / "v.bin"
    p.write_bytes(_ts(5))
    assert detect_format(p) == "ts"


def test_m2ts_packets_with_a_timestamp(tmp_path):
    """Cameras write .mts with 4 more bytes before each packet."""
    p = tmp_path / "v.mts"
    p.write_bytes((b"\x00\x01\x02\x03\x47" + b"\x00" * 187) * 5)
    assert detect_format(p) == "ts"


def test_text_starting_with_g_is_not_ts(tmp_path):
    p = tmp_path / "t.txt"
    p.write_bytes(b"Good morning. " * 100)
    assert detect_format(p) == "txt"


@pytest.mark.parametrize(
    ("fmt", "packet"),
    [("ogv", b"\x80theora"), ("opus", b"OpusHead"), ("ogg", b"\x01vorbis")],
)
def test_ogg_by_its_first_packet(tmp_path, fmt, packet):
    p = tmp_path / "a.bin"
    p.write_bytes(b"OggS" + b"\x00" * 22 + b"\x01\x1e" + packet + b"\x00" * 64)
    assert detect_format(p) == fmt


@pytest.mark.parametrize(
    "head",
    [
        _ftyp(b"avif", b"avif", b"mif1", b"miaf"),
        _ftyp(b"heic", b"mif1", b"heic"),
    ],
)
def test_other_iso_media_is_not_mp4(tmp_path, head):
    p = tmp_path / "x.bin"
    p.write_bytes(head)
    with pytest.raises(InvalidInputError):  # not mp4; their own formats arrive in #24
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
        ("ts", "MPEG-TS"),
        ("3gp", "3GP"),
        ("opus", "Opus"),
        ("m4a", "M4A"),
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
