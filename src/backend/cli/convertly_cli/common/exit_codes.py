"""Process exit statuses: one per error code, plus the table shown in `--help`."""

EXIT_CODES: dict[str, int] = {
    "error": 1,
    "unsupported": 2,
    "invalid_options": 2,
    "usage": 2,
    "invalid_input": 3,
    "input_too_large": 3,
    "output_exists": 3,
    "batch_failed": 4,
    "password_required": 4,
    "wrong_password": 4,
    "missing_tool": 5,
    "conversion_failed": 6,
    "timeout": 6,
    "cancelled": 130,  # the CLI never cancels a conversion; treated like an interrupt
    "interrupted": 130,
}

MEANINGS: dict[int, str] = {
    0: "converted",
    1: "unexpected error",
    2: "usage: bad format or option, folder without -r, nothing to convert",
    3: "input problem: missing, unreadable, too large, output exists",
    4: "password required or incorrect, or some files in a batch failed",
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
