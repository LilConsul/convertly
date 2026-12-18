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


def test_shared_codes_keep_the_value_and_explanation_of_their_error_code():
    from convertly_core.errors import BatchErrorCode, ErrorCode, UnpackErrorCode

    assert BatchErrorCode.TIMEOUT == "timeout"
    assert BatchErrorCode.TIMEOUT.doc == ErrorCode.TIMEOUT.doc
    assert UnpackErrorCode.STORAGE_QUOTA_EXCEEDED.doc == ErrorCode.STORAGE_QUOTA_EXCEEDED.doc
    assert ErrorCode("not_found") is ErrorCode.NOT_FOUND


def test_a_code_without_an_explanation_cannot_be_declared():
    from convertly_core.errors import DocumentedCode

    # ty refuses such a member statically too; the functional form gets past it to Python.
    with pytest.raises(TypeError):
        DocumentedCode("Broken", [("NOPE", "nope")])
