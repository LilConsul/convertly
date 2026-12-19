"""`plan_pairs` and `number_clashes`: batch planning on formats, without reading files."""

from typing import override

import pytest
from pydantic import Field, SecretStr

from convertly_core.engine.batch import (
    PairPlan,
    Skipped,
    SkippedPairPlan,
    number_clashes,
    plan_pairs,
)
from convertly_core.errors import InvalidOptionsError, SkipCode, UnsupportedConversionError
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


def test_pairs_get_their_converter_and_the_options_it_keeps():
    png, gif = plan_pairs([("png", "webp"), ("gif", "webp")], {"quality": 70})
    assert png == PairPlan("webp", "img", "fast", {"quality": 70})
    assert gif == PairPlan("webp", "gif2webp", "fast", {})


def test_kept_options_are_as_given_not_coerced():
    [png] = plan_pairs([("png", "webp")], {"quality": "70"})
    assert png == PairPlan("webp", "img", "fast", {"quality": "70"})


def test_secret_detection_uses_the_converter_for_each_pair(make_converter):
    registry.register(make_converter("plain", {"bmp"}, {"webp"}, fields={"key": (str, "")}))
    registry.register(
        make_converter("private", {"tiff"}, {"webp"}, fields={"key": (SecretStr, "")})
    )

    [plain] = plan_pairs([("bmp", "webp")], {"key": "public-value"})
    [private] = plan_pairs([("tiff", "webp")], {"key": "private-value"})

    assert plain == PairPlan("webp", "plain", "fast", {"key": "public-value"})
    assert private == PairPlan("webp", "private", "fast", {}, {"key": SecretStr("private-value")})


def test_same_format_and_unsupported_pairs_are_skipped():
    same, unsupported = plan_pairs([("webp", "webp"), ("pdf", "webp")], {})
    assert same == SkippedPairPlan("webp", Skipped(SkipCode.SAME_FORMAT, "already webp"))
    assert unsupported == SkippedPairPlan(
        "webp", Skipped(SkipCode.UNSUPPORTED, "pdf -> webp is not supported")
    )


def test_same_format_needs_a_validated_secret(make_converter):
    registry.register(
        make_converter("unlock", {"pdf"}, {"pdf"}, fields={"key": (SecretStr | None, None)})
    )
    pairs = [("pdf", "pdf")]
    for options in ({}, {"key": None}):
        assert plan_pairs(pairs, options) == [
            SkippedPairPlan("pdf", Skipped(SkipCode.SAME_FORMAT, "already pdf"))
        ]
    assert plan_pairs(pairs, {"key": "secret"}) == [
        PairPlan("pdf", "unlock", "fast", {}, {"key": SecretStr("secret")})
    ]


def test_a_value_rejected_by_every_holder_raises():
    with pytest.raises(InvalidOptionsError):
        plan_pairs([("png", "webp"), ("jpg", "webp")], {"quality": 500})


def test_a_value_rejected_by_one_holder_is_dropped_there(make_converter):
    registry.register(
        make_converter("bmp2webp", {"bmp"}, {"webp"}, fields={"quality": (int, Field(50, le=60))})
    )
    png, bmp = plan_pairs([("png", "webp"), ("bmp", "webp")], {"quality": 90})
    assert png == PairPlan("webp", "img", "fast", {"quality": 90})
    assert bmp == PairPlan("webp", "bmp2webp", "fast", {})


def test_an_option_no_converter_has_raises():
    with pytest.raises(InvalidOptionsError) as caught:
        plan_pairs([("png", "webp")], {"qualty": 70})
    assert caught.value.errors[0]["loc"] == ("qualty",)
    # The CLI's wording for the same mistake (`--qualty`), from core's one helper.
    assert str(caught.value) == "No such option 'qualty'. Did you mean 'quality'?"


def test_unknown_target_raises():
    with pytest.raises(UnsupportedConversionError):
        plan_pairs([("png", "nope")], {})


def test_requirements_are_never_checked(make_converter):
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
    [needy] = plan_pairs([("bmp", "webp")], {})
    assert needy == PairPlan("webp", "needy", "fast", {})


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
