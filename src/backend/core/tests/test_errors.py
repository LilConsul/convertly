import pytest
from pydantic import SecretStr

from convertly_core import errors as e

ALL = {
    e.ConvertlyError: "error",
    e.UnsupportedConversion: "unsupported",
    e.InvalidOptions: "invalid_options",
    e.InvalidInput: "invalid_input",
    e.InputTooLarge: "input_too_large",
    e.OutputExists: "output_exists",
    e.PasswordRequired: "password_required",
    e.WrongPassword: "wrong_password",
    e.MissingTool: "missing_tool",
    e.ConversionFailed: "conversion_failed",
}


@pytest.mark.parametrize(("cls", "code"), ALL.items())
def test_codes(cls, code):
    assert cls.code == code
    assert issubclass(cls, e.ConvertlyError)


def test_template_renders():
    name = "a.pdf"
    assert str(e.WrongPassword(t"Cannot open {name}")) == "Cannot open a.pdf"


def test_secret_redacted_in_str_and_fields():
    pw = SecretStr("hunter2")
    err = e.WrongPassword(t"bad {pw}")
    assert str(err) == "bad ***"
    assert err.fields == {"pw": "***"}
    assert "hunter2" not in repr(err.fields)


def test_fields_keep_raw_values():
    name, size = "a", 3
    assert e.InvalidInput(t"{name} is {size}").fields == {"name": "a", "size": 3}


def test_conversion_and_format_spec():
    x = 0.5
    assert str(e.ConvertlyError(t"{x:.0%} {x!r}")) == "50% 0.5"


def test_plain_string():
    err = e.ConvertlyError("plain")
    assert (str(err), err.fields) == ("plain", {})


def test_invalid_options_carries_errors():
    err = e.InvalidOptions("bad", errors=[{"loc": ("quality",), "msg": "x", "type": "t"}])
    assert err.errors[0]["loc"] == ("quality",)
