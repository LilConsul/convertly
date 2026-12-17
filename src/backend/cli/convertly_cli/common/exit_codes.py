"""Process exit statuses: one per error code, plus the table shown in `--help`."""

from enum import StrEnum

from convertly_core.errors import ConversionCancelledError, ErrorCode


class CliCode(StrEnum):
    """The CLI's own error codes, next to the core's `ErrorCode`."""

    ERROR = "error"
    USAGE = "usage"
    BATCH_FAILED = "batch_failed"
    INTERRUPTED = "interrupted"


EXIT_CODES: dict[str, int] = {
    CliCode.ERROR: 1,
    ErrorCode.UNSUPPORTED: 2,
    ErrorCode.INVALID_OPTIONS: 2,
    CliCode.USAGE: 2,
    ErrorCode.INVALID_INPUT: 3,
    ErrorCode.INPUT_TOO_LARGE: 3,
    ErrorCode.OUTPUT_EXISTS: 3,
    ErrorCode.PASSWORD_REQUIRED: 3,
    ErrorCode.WRONG_PASSWORD: 3,
    CliCode.BATCH_FAILED: 4,
    ErrorCode.MISSING_TOOL: 5,
    ErrorCode.CONVERSION_FAILED: 6,
    ErrorCode.TIMEOUT: 6,
    ConversionCancelledError.code: 130,  # the CLI never cancels a conversion; treated like an interrupt
    CliCode.INTERRUPTED: 130,
}

MEANINGS: dict[int, str] = {
    0: "converted",
    1: "unexpected error",
    2: "usage: bad format or option, folder without -r, nothing to convert",
    3: "input problem: missing, unreadable, too large, output exists, or password required or incorrect",
    4: "other batch failures",
    5: "a required tool is missing",
    6: "the conversion failed or timed out",
    130: "interrupted",
}


def exit_status(code: str) -> int:
    """Exit status for an error code; unknown codes are 1."""
    return EXIT_CODES.get(code, 1)


def epilog() -> str:
    """The exit-code table, as the group's help epilog.

    rich-click strips each blank-line-separated paragraph and joins its lines, so every row is a
    paragraph of its own, and the status is left-aligned: the meanings start in the same column.
    """
    rows = "\n\n".join(f"{status:<3}  {meaning}" for status, meaning in MEANINGS.items())
    return f"Exit codes:\n\n{rows}"
