import re

import pytest
from pydantic import TypeAdapter, ValidationError

from convertly_core.framework.options import (
    Bitrate,
    Dimensions,
    FormatName,
    PageRange,
    Quality,
    Timestamp,
    choice_labels,
    sentence_case,
)


def ok(tp, value):
    return TypeAdapter(tp).validate_python(value)


def bad(tp, value):
    with pytest.raises(ValidationError) as exc:
        TypeAdapter(tp).validate_python(value)
    return exc.value


def test_quality():
    assert ok(Quality, 1) == 1
    assert ok(Quality, 100) == 100
    assert ok(Quality, "85") == 85
    bad(Quality, 0)
    bad(Quality, 101)


@pytest.mark.parametrize(
    "raw",
    [
        "800x600",
        "800X600",
        "800*600",
        "800\u00d7600",
        "800 600",
        "800,600",
        "800;600",
        "800:600",
        " 800 * 600 ",
        "800 x 600",
        "800/600",
        "800 / 600",
        (800, 600),
        [800, 600],
    ],
)
def test_dimensions_parse(raw):
    assert ok(Dimensions, raw) == (800, 600)


def test_dimensions_one_number_is_a_square():
    assert ok(Dimensions, "80") == (80, 80)


@pytest.mark.parametrize("raw", ["", "0x5", "-1x5", "axb", "800//600", "800**600", "800x", "x600"])
def test_dimensions_reject(raw):
    bad(Dimensions, raw)


def test_dimensions_dump_and_schema():
    ta = TypeAdapter(Dimensions)
    assert ta.dump_python((800, 600), mode="json") == "800x600"
    schema = ta.json_schema()
    assert schema["examples"] == ["800x600"]
    assert re.fullmatch(schema["pattern"], "800 * 600")


@pytest.mark.parametrize(
    ("raw", "serialized"), [("1-3,5", "1-3,5"), (" 2 , 4-6 ", "2,4-6"), ("2", "2")]
)
def test_page_range_round_trip(raw, serialized):
    adapter = TypeAdapter(PageRange)
    pages = adapter.validate_python(raw)
    assert adapter.dump_python(pages, mode="json") == serialized
    assert adapter.validate_strings(serialized) == pages
    assert re.fullmatch(adapter.json_schema()["pattern"], raw)


@pytest.mark.parametrize("raw", ["", "0", "2-1", "1,,3", "1 3", [1], [1, 2], 1])
def test_page_range_rejects_invalid_selections(raw):
    bad(PageRange, raw)


def test_format_name():
    assert ok(FormatName, " JPEG ") == "jpg"
    bad(FormatName, "xyz")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("high_quality", "High quality"),
        ("min_ssim", "Min SSIM"),
        ("dpi", "DPI"),
        ("crf_value", "CRF value"),
        ("FAST", "Fast"),
        ("1", "1"),
    ],
)
def test_sentence_case(text, expected):
    assert sentence_case(text) == expected


def test_choice_labels_schema_extra():
    assert choice_labels({"fast": "Fast (lower quality)"}) == {
        "choice_labels": {"fast": "Fast (lower quality)"}
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (2, 2.0),
        (2.5, 2.5),
        ("2", 2.0),
        ("2.5", 2.5),
        (" 90 ", 90.0),
        ("1:30", 90.0),
        ("0:01:30.5", 90.5),
        ("1:00:00", 3600.0),
    ],
)
def test_timestamp_parse(raw, expected):
    assert ok(Timestamp, raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "abc", "-1", -1, "1:60", "1:2:3:4", "nan", "inf", float("inf"), "1:-5", ":30"]
)
def test_timestamp_reject(raw):
    bad(Timestamp, raw)


def test_timestamp_dump_and_schema():
    ta = TypeAdapter(Timestamp)
    assert ta.dump_python(90.0, mode="json") == "90"
    assert ta.dump_python(90.25, mode="json") == "90.25"
    schema = ta.json_schema()
    assert schema["type"] == "string"
    assert all(re.fullmatch(schema["pattern"], text) for text in ("2", "2.5", "1:30", "0:01:30.5"))


@pytest.mark.parametrize("raw", [192, "192", "192k", " 192K "])
def test_bitrate_parse(raw):
    assert ok(Bitrate, raw) == 192


@pytest.mark.parametrize("raw", ["", "31k", 31, "513k", "192kb", "1.5k", "-192"])
def test_bitrate_reject(raw):
    bad(Bitrate, raw)


def test_bitrate_dump_and_schema():
    ta = TypeAdapter(Bitrate)
    assert ta.dump_python(192, mode="json") == "192k"
    schema = ta.json_schema()
    assert schema["examples"] == ["192k"]
    assert re.fullmatch(schema["pattern"], "192k")
