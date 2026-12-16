from convertly_cli.common.exit_codes import EXIT_CODES, MEANINGS, exit_status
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


def test_exit_code_table_is_aligned():
    import re

    from cli.tests.conftest import run

    row = re.compile(r"^\s*\d+\s+(?=\S)")
    rows = [m for ln in run("--help").stdout.splitlines() if (m := row.match(ln))]
    assert len(rows) == len(MEANINGS)
    assert len({m.end() for m in rows}) == 1


def test_every_core_error_code_has_a_status():
    from convertly_core import errors

    codes = {
        cls.code
        for cls in vars(errors).values()
        if isinstance(cls, type) and issubclass(cls, errors.ConvertlyError)
    }
    assert codes <= set(EXIT_CODES)


def test_exit_code_4_in_table():
    from convertly_cli.common.exit_codes import epilog

    assert exit_status("batch_failed") == 4
    assert exit_status("password_required") == exit_status("wrong_password") == 4
    assert "4    password required or incorrect, or some files in a batch failed" in epilog()
