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


def test_json_true_is_not_a_legacy_font(tmp_path):
    path = tmp_path / "flag.json"
    path.write_bytes(b"true")
    assert detect_format(path) == "json"


HEADS = [
    ("ttf", b"\x00\x01\x00\x00"),
    ("ttf", b"true"),
    ("otf", b"OTTO"),
    ("ttc", b"ttcf"),
    ("woff", b"wOFF"),
    ("woff2", b"wOF2"),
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
    ("mp3", b"\xff\xf3\x90"),  # MPEG 2
    ("mp3", b"\xff\xfa\x90"),  # with a checksum
    ("aac", b"\xff\xf1\x50\x80"),
    ("aac", b"\xff\xf9\x50\x80"),
    ("aac", b"\xff\xf0\x50\x80"),  # with a checksum
    ("aiff", b"FORM\x00\x00\x00\x00AIFFCOMM"),
    ("aiff", b"FORM\x00\x00\x00\x00AIFCFVER"),
    ("amr", b"#!AMR\n"),
    ("amr", b"#!AMR-WB\n"),
    ("ape", b"MAC \x96\x0f"),
    ("ac3", b"\x0b\x77"),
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


def _id3(tag: bytes) -> bytes:
    size = len(tag)
    return b"ID3\x04\x00\x00" + bytes([0, size >> 14 & 127, size >> 7 & 127, size & 127]) + tag


@pytest.mark.parametrize(("fmt", "frame"), [("aac", b"\xff\xf1\x50\x80"), ("mp3", b"\xff\xfb\x90")])
@pytest.mark.parametrize("size", [0, 300, 20_000])  # the last one ends past the detected head
def test_the_frame_after_an_id3_tag_decides(tmp_path, fmt, frame, size):
    p = tmp_path / "file.bin"
    p.write_bytes(_id3(b"\x00" * size) + frame + b"\x00" * 64)
    assert detect_format(p) == fmt


def _box(kind: bytes, content: bytes) -> bytes:
    return (8 + len(content)).to_bytes(4, "big") + kind + content


def _m4a(codec: bytes, *before_moov: bytes) -> bytes:
    box = _box(b"stsd", b"\x00" * 7 + b"\x01" + _box(codec, b"\x00" * 28))
    for kind in (b"stbl", b"minf", b"mdia", b"trak", b"moov"):
        box = _box(kind, box)
    return _box(b"ftyp", b"M4A \x00\x00\x00\x00M4A ") + b"".join(before_moov) + box


@pytest.mark.parametrize(("fmt", "codec"), [("alac", b"alac"), ("m4a", b"mp4a")])
@pytest.mark.parametrize("media", [(), (_box(b"mdat", b"\x00" * 9000),)], ids=["first", "last"])
def test_alac_by_the_codec_in_an_m4a(tmp_path, fmt, codec, media):
    p = tmp_path / "a.bin"
    p.write_bytes(_m4a(codec, *media))
    assert detect_format(p) == fmt


def test_damaged_boxes_stay_m4a(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(_m4a(b"alac", b"\x00\x00\x00\x02free"))  # smaller than its own header
    assert detect_format(p) == "m4a"


def _element(name: str, content: bytes) -> bytes:
    return bytes.fromhex(name) + (0x1000_0000 | len(content)).to_bytes(4, "big") + content


def _matroska(*types: int, doctype: bytes = b"matroska", void: int = 0) -> bytes:
    tracks = b"".join(_element("AE", _element("83", bytes([kind]))) for kind in types)
    children = _element("EC", b"\x00" * void) + _element("1654AE6B", tracks)
    return _element("1A45DFA3", _element("4282", doctype)) + _element("18538067", children)


@pytest.mark.parametrize(
    ("fmt", "data"),
    [
        ("mka", _matroska(2)),
        ("mka", _matroska(2, void=5000)),  # some programs leave room in front
        ("mka", _matroska(2, 17)),  # with lyrics
        ("mkv", _matroska(1, 2)),
        ("mkv", _matroska(17)),
        ("webm", _matroska(2, doctype=b"webm")),
    ],
)
def test_matroska_by_its_tracks(tmp_path, fmt, data):
    p = tmp_path / "a.bin"
    p.write_bytes(data)
    assert detect_format(p) == fmt


_AUDIO = "409E69F84D5BCF11A8FD00805F5C442B"
_VIDEO = "C0EF19BC4D5BCF11A8FD00805F5C442B"


@pytest.mark.parametrize(("fmt", "kinds"), [("wma", [_AUDIO]), ("wmv", [_AUDIO, _VIDEO])])
def test_asf_by_its_streams(tmp_path, fmt, kinds):
    def make(guid: str, content: bytes) -> bytes:
        return bytes.fromhex(guid) + (24 + len(content)).to_bytes(8, "little") + content

    streams = [
        make("9107DCB7B7A9CF118EE600C00C205365", bytes.fromhex(k) + b"\x00" * 38) for k in kinds
    ]
    p = tmp_path / "a.bin"
    p.write_bytes(make("3026B2758E66CF11A6D900AA0062CE6C", b"\x00" * 6 + b"".join(streams)))
    assert detect_format(p) == fmt


def test_text_starting_with_mac_is_not_ape(tmp_path):
    p = tmp_path / "t.txt"
    p.write_bytes(b"MAC addresses")
    assert detect_format(p) == "txt"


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
        ("t.yaml", b"a: 1\n", "yaml"),
        ("t.yml", b"a: 1\n---\nb: 2\n", "yaml"),  # several documents are valid YAML
        ("t.toml", b"a = 1\n", "toml"),
        ("logo.SVG", b'<?xml version="1.0"?><!-- logo --><svg/>', "svg"),
        ("logo.svg", b'<s:svg xmlns:s="http://www.w3.org/2000/svg"/>', "svg"),
        ("logo.SVGZ", b"\x1f\x8b\x08", "svgz"),
        ("t.xml", b"<a>1</a>", "xml"),
        ("t.plist", b'<plist version="1.0"><true/></plist>', "plist"),
        ("t.bin", b'<?xml version="1.0"?>\n<!DOCTYPE plist PUBLIC "x" "y">\n<plist/>', "plist"),
        ("t.bin", b"bplist00\x00", "plist"),
        ("notes.txt", b"the <!DOCTYPE plist line", "txt"),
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
        ("bad.yaml", b"a: [1"),
        ("tag.yaml", b"!!python/object/apply:os.system ['x']"),
        ("time.yaml", b"!!timestamp foo"),  # PyYAML raises AttributeError
        ("bool.yaml", b"!!bool foo"),  # and KeyError
        ("deep.yaml", b"[" * 100_000),
        ("bad.toml", b"a = = 1"),
        ("bad.svg", b"<html><svg/></html>"),
        ("bad.svg", b"<svg-icon/>"),
        ("bad.svg", b'<svg xmlns="urn:other"/>'),
        ("bad.svgz", b"<svg/>"),
        ("bad.xml", b"<a><b></a>"),
        ("bad.plist", b"<a/>"),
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
    ("fmt", "head"),
    [
        ("avif", _ftyp(b"avif", b"avif", b"mif1", b"miaf", b"isom")),
        ("avif", _ftyp(b"avis", b"avis", b"msf1", b"iso8")),
        ("avif", _ftyp(b"mif1", b"mif1", b"avif", b"isom")),
        ("heic", _ftyp(b"heic", b"mif1", b"heic", b"isom")),
        ("heic", _ftyp(b"heix", b"mif1", b"heix", b"isom")),
        ("heic", _ftyp(b"hevm", b"hevm", b"isom")),
        ("heic", _ftyp(b"hevs", b"hevs", b"isom")),
        ("heic", _ftyp(b"mif1", b"mif1", b"isom")),
    ],
)
def test_iso_media_images_are_detected_by_brand(tmp_path, fmt, head):
    p = tmp_path / "x.mp4"
    p.write_bytes(head)
    assert detect_format(p) == fmt


@pytest.mark.parametrize(("major", "fmt"), [(b"isom", "mp4"), (b"heic", "heic"), (b"avif", "avif")])
def test_iso_box_size_that_matches_ico_header(tmp_path, major, fmt):
    p = tmp_path / "image.ico"
    # A 256-byte ftyp box starts with the same four bytes as an ICO.
    p.write_bytes(_ftyp(major, *([b"isom"] * 60)))
    assert detect_format(p) == fmt


@pytest.mark.parametrize(("offset", "value"), [(1, 2), (2, 0), (12, 0), (16, 8)])
def test_tga_rejects_malformed_headers_even_with_footer(tmp_path, offset, value):
    head = bytearray(b"\x00\x00\x02" + bytes(9) + b"\x01\x00\x01\x00\x18\x00")
    head[offset] = value
    p = tmp_path / "image.tga"
    p.write_bytes(head + bytes(11) + b"TRUEVISION-XFILE.\x00")
    with pytest.raises(InvalidInputError):
        detect_format(p)


@pytest.mark.parametrize(("magic", "fmt"), [(b"P1", "pbm"), (b"P2", "pgm"), (b"P3", "ppm")])
def test_plain_netpbm_with_comments(tmp_path, magic, fmt):
    p = tmp_path / "image"
    p.write_bytes(magic + b"\n# width and height\n2 1\n")
    assert detect_format(p) == fmt


def test_netpbm_prefix_in_plain_text(tmp_path):
    p = tmp_path / "image.txt"
    p.write_text("P3 is the third paragraph.")
    assert detect_format(p) == "txt"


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
        ("alac", "ALAC"),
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
        "data": "Data",
        "font": "Font",
    }
