import pytest

from convertly_core import errors as e

ALL = {
    e.ConvertlyError: "error",
    e.UnsupportedConversionError: "unsupported",
    e.InvalidOptionsError: "invalid_options",
    e.InvalidInputError: "invalid_input",
    e.InputTooLargeError: "input_too_large",
    e.OutputExistsError: "output_exists",
    e.MissingToolError: "missing_tool",
    e.ConversionFailedError: "conversion_failed",
    e.ToolTimeoutError: "timeout",
    e.ConversionCancelledError: "cancelled",
    e.ZipUnsafeError: "zip_unsafe",
    e.ZipTooLargeError: "zip_too_large",
}


@pytest.mark.parametrize(("cls", "code"), ALL.items())
def test_codes(cls, code):
    assert cls.code == code
    assert issubclass(cls, e.ConvertlyError)


def test_message():
    assert str(e.InvalidInputError("a.png is empty")) == "a.png is empty"


def test_invalid_options_carries_errors():
    err = e.InvalidOptionsError("bad", errors=[{"loc": ("quality",), "msg": "x", "type": "t"}])
    assert (str(err), err.errors[0]["loc"]) == ("bad", ("quality",))


def test_unsupported_defaults_are_empty():
    err = e.UnsupportedConversionError("x")
    assert (err.source, err.target, err.possible, err.suggestions) == (None, None, (), ())


def test_every_error_code_is_explained():
    from convertly_core.errors import ERROR_DOCS, BatchErrorCode, ErrorCode, UnpackErrorCode

    codes = {c.value for enum in (ErrorCode, BatchErrorCode, UnpackErrorCode) for c in enum}
    assert codes == set(ERROR_DOCS)
    assert all(text.endswith(".") for text in ERROR_DOCS.values())
