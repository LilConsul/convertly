"""Font conversion with small, generated TrueType and CFF fonts."""

import pytest

from convertly_core import (
    InvalidInputError,
    InvalidOptionsError,
    UnsupportedConversionError,
    convert,
    validate_conversion,
)
from convertly_core.formats import detect_format

pytest.importorskip("brotli")
ttlib = pytest.importorskip("fontTools.ttLib")
Program = pytest.importorskip("fontTools.ttLib.tables.ttProgram").Program
FontBuilder = pytest.importorskip("fontTools.fontBuilder").FontBuilder
TTGlyphPen = pytest.importorskip("fontTools.pens.ttGlyphPen").TTGlyphPen
T2CharStringPen = pytest.importorskip("fontTools.pens.t2CharStringPen").T2CharStringPen


def _font(path):
    ttf = path.suffix == ".ttf"
    builder = FontBuilder(1000, isTTF=ttf)
    cmap = {code: f"uni{code:04X}" for code in (65, 66, 233, *range(0x400, 0x500))}
    names = [".notdef", *cmap.values(), "unmapped"]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(cmap)
    glyphs = {}
    for i, name in enumerate(names):
        pen = TTGlyphPen(None) if ttf else T2CharStringPen(600, None)
        pen.moveTo((0, 0))
        pen.lineTo((100 + i, 700))
        pen.lineTo((500, 0))
        pen.closePath()
        glyphs[name] = pen.glyph() if isinstance(pen, TTGlyphPen) else pen.getCharString()
    if ttf:
        program = glyphs["uni0041"].program
        assert isinstance(program, Program)
        program.fromBytecode(b"\x00")
        builder.setupGlyf(glyphs)
    else:
        builder.setupCFF("Sample", {}, glyphs, {})
    builder.setupHorizontalMetrics(dict.fromkeys(names, (600, 0)))
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable(
        {"familyName": {"en": "Sample", "fr": "Exemple"}, "styleName": "Regular"}
    )
    builder.setupOS2()
    builder.setupPost()
    builder.save(path)
    return path


@pytest.mark.parametrize("desktop", ["ttf", "otf"])
@pytest.mark.parametrize("web", ["woff", "woff2"])
def test_round_trip_preserves_every_glyph(tmp_path, desktop, web):
    src = _font(tmp_path / f"sample.{desktop}")
    wrapped = convert(src, web).output
    assert detect_format(wrapped) == web
    back = convert(wrapped, desktop, out_dir=tmp_path / "back").output
    assert detect_format(back) == desktop
    with ttlib.TTFont(src) as original, ttlib.TTFont(back) as result:
        assert result.getGlyphOrder() == original.getGlyphOrder()
        assert result.getBestCmap() == original.getBestCmap()


def test_collection_selects_first_or_requested_font(tmp_path):
    collection = ttlib.TTCollection()
    with (
        ttlib.TTFont(_font(tmp_path / "one.ttf")) as first,
        ttlib.TTFont(_font(tmp_path / "two.otf")) as second,
    ):
        collection.fonts = [first, second]
        src = tmp_path / "collection.ttc"
        collection.save(src)
    assert detect_format(convert(src, "ttf").output) == "ttf"
    assert detect_format(convert(src, "otf", {"index": 1}).output) == "otf"
    with pytest.raises(InvalidOptionsError, match="index"):
        convert(src, "woff", {"index": 2})


@pytest.mark.parametrize(("source", "index"), [("ttf", 1), ("ttc", -1)])
def test_invalid_index(source, index):
    with pytest.raises(InvalidOptionsError):
        validate_conversion(source, "woff", {"index": index})


@pytest.mark.parametrize(("source", "target"), [("ttf", "otf"), ("otf", "ttf")])
def test_outline_conversion_is_unsupported(tmp_path, source, target):
    with pytest.raises(UnsupportedConversionError):
        validate_conversion(source, target, {})
    wrapped = convert(_font(tmp_path / f"sample.{source}"), "woff2").output
    with pytest.raises(UnsupportedConversionError, match=source.upper()):
        convert(wrapped, target)


def test_collection_is_input_only():
    with pytest.raises(UnsupportedConversionError):
        validate_conversion("ttf", "ttc", {})


def test_truncated_font(tmp_path):
    src = tmp_path / "broken"
    src.write_bytes(b"OTTO")
    with pytest.raises(InvalidInputError):
        convert(src, "woff")


@pytest.mark.parametrize(("source", "target"), [("woff", "woff2"), ("woff2", "woff")])
def test_web_to_web(tmp_path, source, target):
    wrapped = convert(_font(tmp_path / "sample.ttf"), source).output
    result = convert(wrapped, target).output
    assert detect_format(result) == target


def test_latin_web_font_is_smaller(tmp_path):
    src = _font(tmp_path / "sample.ttf")
    full = convert(src, "woff2").output
    latin = convert(src, "woff2", {"subset": "latin"}, out_dir=tmp_path / "latin").output
    assert latin.stat().st_size < full.stat().st_size / 2
    with ttlib.TTFont(latin) as font:
        assert set(font.getBestCmap() or {}) == {65, 66, 233}


@pytest.mark.parametrize(
    ("subset", "expected"),
    [("Aé", {65, 233}), ("U+0041-0042,U+0400", {65, 66, 1024}), ("U+0000-00FF", {65, 66, 233})],
)
def test_subset_characters_and_ranges(tmp_path, subset, expected):
    src = _font(tmp_path / "sample.otf")
    out = convert(src, "woff", {"subset": subset}).output
    with ttlib.TTFont(out) as font:
        assert set(font.getBestCmap() or {}) == expected


@pytest.mark.parametrize("subset", ["", "U+FFFF-0001", "U+110000", "U+xyz"])
def test_invalid_subset(subset):
    with pytest.raises(InvalidOptionsError):
        validate_conversion("ttf", "woff", {"subset": subset})


@pytest.mark.parametrize("desktop", ["ttf", "otf"])
@pytest.mark.parametrize("drop", [True, False])
def test_hinting_without_subsetting_keeps_every_glyph(tmp_path, drop, desktop):
    src = _font(tmp_path / f"sample.{desktop}")
    out = convert(src, "woff", {"drop_hinting": drop}).output
    with ttlib.TTFont(src) as original, ttlib.TTFont(out) as font:
        assert font.getGlyphOrder() == original.getGlyphOrder()
        assert font.getTableData("name") == original.getTableData("name")
        if desktop == "ttf":
            assert bool(font["glyf"]["uni0041"].program.getBytecode()) is not drop
