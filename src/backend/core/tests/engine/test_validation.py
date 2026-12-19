import pytest
from pydantic import Field, SecretStr

from convertly_core import (
    InvalidOptionsError,
    MissingToolError,
    UnsupportedConversionError,
    validate_conversion,
)
from convertly_core.framework import Module, register


def test_returns_canonical_target_and_converter():
    checked = validate_conversion("png", "JPEG", {"quality": 80})

    assert checked.target == "jpg"
    assert checked.converter == "image"


def test_unknown_pair_is_unsupported():
    with pytest.raises(UnsupportedConversionError):
        validate_conversion("png", "mp3", {})


def test_invalid_options_carry_field_locations():
    with pytest.raises(InvalidOptionsError) as info:
        validate_conversion("png", "jpg", {"quality": 500})

    assert info.value.errors[0]["loc"] == ("quality",)


def test_options_are_checked_against_the_target():
    with pytest.raises(InvalidOptionsError):
        validate_conversion("png", "png", {"quality": 80})


@pytest.mark.usefixtures("isolated_registry")
def test_missing_requirement_is_reported(make_converter):
    register(
        make_converter(
            "ghost", {"png"}, {"jpg"}, requires=[Module("no_such_module_xyz", extra="ghost")]
        )
    )

    with pytest.raises(MissingToolError):
        validate_conversion("png", "jpg", {})


def test_checked_conversion_carries_the_converter_queue(monkeypatch):
    from convertly_core.framework import registry

    assert validate_conversion("png", "jpg", {}).queue == "fast"

    monkeypatch.setattr(registry.find("png", "jpg"), "queue", "slow")

    assert validate_conversion("png", "jpg", {}).queue == "slow"


def test_checked_options_include_defaults():
    checked = validate_conversion("png", "jpg", {"quality": 80})

    assert checked.options["quality"] == 80
    assert checked.options["strip_metadata"] is True


@pytest.mark.usefixtures("isolated_registry")
def test_submitted_options_keep_public_aliases_and_raw_values(make_converter):
    register(
        make_converter(
            "custom",
            {"png"},
            {"jpg"},
            fields={
                "quality": (int, Field(validation_alias="level")),
                "access_key": (SecretStr, Field(validation_alias="token")),
                "strip_metadata": (bool, True),
            },
        )
    )
    checked = validate_conversion("png", "jpg", {"level": "80", "token": "private"})

    assert checked.submitted_options == {"level": "80"}
    assert checked.options == {"quality": 80, "strip_metadata": True}
    assert checked.secrets == {"access_key": SecretStr("private")}


def test_checked_options_leave_out_unset_fields():
    assert "quality" not in validate_conversion("png", "jpg", {}).options


@pytest.mark.usefixtures("isolated_registry")
def test_validate_can_skip_the_requirement_check(make_converter):
    register(
        make_converter(
            "ghost", {"png"}, {"jpg"}, requires=[Module("no_such_module_xyz", extra="ghost")]
        )
    )

    with pytest.raises(MissingToolError):
        validate_conversion("png", "jpg")
    assert validate_conversion("png", "jpg", check_requirements=False).converter == "ghost"
