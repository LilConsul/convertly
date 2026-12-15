"""`plan_pairs` and `number_clashes`: batch planning on formats, without reading files."""

from typing import override

import pytest
from pydantic import Field

from convertly_core.engine.batch import PairPlan, Skipped, number_clashes, plan_pairs
from convertly_core.errors import InvalidOptionsError, UnsupportedConversionError
from convertly_core.framework import registry
from convertly_core.framework.requirements import Requirement


@pytest.fixture(autouse=True)
def converters(isolated_registry, make_converter):  # noqa: ARG001 - registers into it
    registry.register(
        make_converter(
            "img", {"png", "jpg"}, {"webp"}, fields={"quality": (int, Field(80, le=100))}
        )
    )
    registry.register(make_converter("gif2webp", {"gif"}, {"webp"}))


def test_pairs_get_their_converter_and_fitted_options():
    png, gif = plan_pairs([("png", "webp"), ("gif", "webp")], {"quality": 70})
    assert png == PairPlan("png", "webp", "img", {"quality": 70}, (), None)
    assert (gif.converter, gif.options, gif.dropped, gif.outcome) == (
        "gif2webp",
        {},
        ("quality",),
        None,
    )


def test_same_format_and_unsupported_pairs_are_skipped():
    same, unsupported = plan_pairs([("webp", "webp"), ("pdf", "webp")], {})
    assert same.outcome == Skipped("same_format", "already webp")
    assert unsupported.outcome == Skipped("unsupported", "pdf -> webp is not supported")
    assert same.converter is None


def test_a_value_rejected_by_every_holder_raises():
    with pytest.raises(InvalidOptionsError):
        plan_pairs([("png", "webp"), ("jpg", "webp")], {"quality": 500})


def test_a_value_rejected_by_one_holder_is_dropped_there(make_converter):
    registry.register(
        make_converter("bmp2webp", {"bmp"}, {"webp"}, fields={"quality": (int, Field(50, le=60))})
    )
    png, bmp = plan_pairs([("png", "webp"), ("bmp", "webp")], {"quality": 90})
    assert (png.options["quality"], png.dropped) == (90, ())
    assert bmp.dropped == ("quality",)


def test_an_option_no_converter_has_raises():
    with pytest.raises(InvalidOptionsError) as caught:
        plan_pairs([("png", "webp")], {"qualty": 70})
    assert caught.value.errors[0]["loc"] == ("qualty",)


def test_unknown_target_raises():
    with pytest.raises(UnsupportedConversionError):
        plan_pairs([("png", "nope")], {})


def test_requirements_are_checked_only_when_asked(make_converter):
    class Missing(Requirement):
        label = "tool"
        kind = "program"

        @override
        def missing_reason(self) -> str | None:
            return "tool not found"

        @override
        def install_hint(self) -> str:
            return "install the tool"

    registry.register(make_converter("needy", {"bmp"}, {"webp"}, requires=[Missing()]))
    [unchecked] = plan_pairs([("bmp", "webp")], {}, check_requirements=False)
    [checked] = plan_pairs([("bmp", "webp")], {})
    assert unchecked.outcome is None
    assert checked.outcome is not None
    assert checked.outcome.code == "missing_tool"


def test_number_clashes_like_the_cli():
    assert number_clashes(["a.webp", "A.webp", "a.webp", "b", "a-1.webp"]) == [
        "a.webp",
        "A-2.webp",
        "a-3.webp",
        "b",
        "a-1.webp",
    ]


def test_number_clashes_keeps_folders():
    assert number_clashes(["x/a.webp", "x/a.webp", "y/a.webp"]) == [
        "x/a.webp",
        "x/a-1.webp",
        "y/a.webp",
    ]
