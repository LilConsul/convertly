from convertly_cli.exit_codes import EXIT_CODES, MEANINGS, exit_status
from convertly_core import errors


def test_every_core_error_code_has_an_exit_code():
    codes = {
        cls.code
        for cls in vars(errors).values()
        if isinstance(cls, type) and issubclass(cls, errors.ConvertlyError)
    }
    assert codes <= EXIT_CODES.keys()
    assert EXIT_CODES["timeout"] == EXIT_CODES["conversion_failed"]


def test_cli_only_codes():
    assert (EXIT_CODES["usage"], EXIT_CODES["interrupted"]) == (2, 130)


def test_unknown_code_is_one():
    assert exit_status("nope") == 1
    assert exit_status("missing_tool") == 5


def test_every_status_has_a_meaning():
    assert set(EXIT_CODES.values()) | {0} <= MEANINGS.keys()
