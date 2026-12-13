from typing import Annotated

import pytest
from pydantic import Field

from convertly_cli.common.output import Failure
from convertly_cli.convert.batch_options import options_by_converter

Quality = Annotated[int | None, Field(ge=1, le=100)]


@pytest.fixture
def img(make_converter):
    return make_converter(
        "img",
        {"png"},
        {"webp"},
        fields={"quality": (Quality, None), "strip_metadata": (bool, True)},
    )


@pytest.fixture
def gif2webp(make_converter):
    return make_converter("gif2webp", {"gif"}, {"webp"})


@pytest.fixture
def loose(make_converter):
    """A converter whose `--quality` is a word, not a number: it takes any value."""
    return make_converter("loose", {"bmp"}, {"webp"}, fields={"quality": (str | None, None)})


def test_options_by_converter_splits_by_class(img, gif2webp):
    assert options_by_converter(["--quality", "70"], [img, gif2webp]) == {
        "img": {"quality": 70},
        "gif2webp": {},
    }


def test_attached_values_and_flags_are_grouped(img):
    result = options_by_converter(["--quality=70", "--no-strip-metadata"], [img])
    assert result == {"img": {"quality": 70, "strip_metadata": False}}


def test_each_class_gets_a_value_of_its_own_type(img, loose):
    assert options_by_converter(["--quality", "70"], [img, loose]) == {
        "img": {"quality": 70},
        "loose": {"quality": "70"},
    }


def test_unknown_flag_everywhere_is_failure(img, gif2webp):
    failure = options_by_converter(["--qualty", "70"], [img, gif2webp])
    assert isinstance(failure, Failure)
    assert failure.code == "usage"
    assert "--qualty" in failure.message
    assert "--quality" in failure.suggestions


def test_value_every_class_rejects_is_failure(img):
    failure = options_by_converter(["--quality", "400"], [img])
    assert isinstance(failure, Failure)
    assert failure.code == "usage"
    assert "--quality" in failure.message


def test_value_one_class_rejects_is_dropped_there(img, loose):
    assert options_by_converter(["--quality", "400"], [img, loose]) == {
        "img": {},
        "loose": {"quality": "400"},
    }


def test_no_options(img, gif2webp):
    assert options_by_converter([], [img, gif2webp]) == {"img": {}, "gif2webp": {}}
