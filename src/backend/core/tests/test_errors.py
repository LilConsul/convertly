import pytest

from convertly_core import errors as e

ALL = {
    e.ConvertlyError: "error",
    e.UnsupportedConversion: "unsupported",
    e.InvalidOptions: "invalid_options",
    e.InvalidInput: "invalid_input",
    e.InputTooLarge: "input_too_large",
    e.OutputExists: "output_exists",
    e.MissingTool: "missing_tool",
    e.ConversionFailed: "conversion_failed",
}


@pytest.mark.parametrize(("cls", "code"), ALL.items())
def test_codes(cls, code):
    assert cls.code == code
    assert issubclass(cls, e.ConvertlyError)


def test_message():
    assert str(e.InvalidInput("a.png is empty")) == "a.png is empty"


def test_invalid_options_carries_errors():
    err = e.InvalidOptions("bad", errors=[{"loc": ("quality",), "msg": "x", "type": "t"}])
    assert (str(err), err.errors[0]["loc"]) == ("bad", ("quality",))
