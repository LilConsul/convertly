import pytest
from pydantic import SecretStr, TypeAdapter, ValidationError

from convertly_core.options.types import (
    Bitrate,
    Dimensions,
    FormatName,
    PageRange,
    Password,
    Quality,
    Ssim,
    format_pages,
)


def ok(tp, value):
    return TypeAdapter(tp).validate_python(value)


def bad(tp, value):
    with pytest.raises(ValidationError) as exc:
        TypeAdapter(tp).validate_python(value)
    return exc.value


def test_quality():
    assert ok(Quality, 1) == 1 and ok(Quality, 100) == 100 and ok(Quality, "85") == 85
    bad(Quality, 0)
    bad(Quality, 101)


def test_ssim():
    assert ok(Ssim, 0.5) == 0.5 and ok(Ssim, 1.0) == 1.0
    bad(Ssim, 0.49)
    bad(Ssim, 1.01)


def test_bitrate():
    assert ok(Bitrate, "192k") == "192k"
    bad(Bitrate, "192")
    bad(Bitrate, "abc")


@pytest.mark.parametrize("raw", ["800x600", "800X600", (800, 600), [800, 600]])
def test_dimensions_parse(raw):
    assert ok(Dimensions, raw) == (800, 600)


@pytest.mark.parametrize("raw", ["800", "0x5", "-1x5", "axb"])
def test_dimensions_reject(raw):
    bad(Dimensions, raw)


def test_dimensions_dump_and_schema():
    ta = TypeAdapter(Dimensions)
    assert ta.dump_python((800, 600), mode="json") == "800x600"
    assert ta.json_schema() == {
        "type": "string",
        "pattern": r"^\d+[xX]\d+$",
        "examples": ["800x600"],
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1-3,5", [1, 2, 3, 5]),
        (" 2 , 4-5 ", [2, 4, 5]),
        ("5,1-2,2", [1, 2, 5]),
        ([1, 2], [1, 2]),
        (3, [3]),
    ],
)
def test_pages_parse(raw, expected):
    assert ok(PageRange, raw) == expected


@pytest.mark.parametrize("raw", ["3-1", "0", "", "a", []])
def test_pages_reject(raw):
    bad(PageRange, raw)


def test_pages_fail_fast():
    assert len(bad(PageRange, ["x", "y", "z"]).errors()) == 1


def test_pages_dump():
    assert format_pages([1, 2, 3, 5]) == "1-3,5"
    assert TypeAdapter(PageRange).dump_python([1, 2, 3, 5], mode="json") == "1-3,5"


def test_format_name():
    assert ok(FormatName, " JPEG ") == "jpg"
    bad(FormatName, "xyz")


def test_password_dump_hidden_unless_revealed():
    ta = TypeAdapter(Password)
    s = ok(Password, "hunter2")
    assert isinstance(s, SecretStr)
    assert ta.dump_python(s, mode="json") == "**********"
    assert ta.dump_python(s, mode="json", context={"reveal_secrets": True}) == "hunter2"


def test_pages_rejects_huge_ranges_quickly(monkeypatch):
    import time

    from convertly_core.settings import get_settings

    monkeypatch.setenv("CONVERTLY_MAX_PDF_PAGES", "500")
    get_settings.cache_clear()
    started = time.perf_counter()
    err = bad(PageRange, "1-2000000000")
    assert time.perf_counter() - started < 0.5
    assert "500" in str(err)
    assert ok(PageRange, "1-500")[-1] == 500
    bad(PageRange, "501")
