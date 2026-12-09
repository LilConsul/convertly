import pytest
from pydantic import TypeAdapter, ValidationError

from convertly_core.framework.options import Dimensions, FormatName, Quality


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


def test_format_name():
    assert ok(FormatName, " JPEG ") == "jpg"
    bad(FormatName, "xyz")
