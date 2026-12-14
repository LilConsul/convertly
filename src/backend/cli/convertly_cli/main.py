"""Entry point: `convertly` runs `main`.

A Tab request is answered from the cached catalog (`completion/fast.py`) before the app is
imported, which is what makes Tab fast. Everything else, and any Tab the fast path is unsure of,
runs the group defined in `convertly_cli.app`. Module-level imports here must stay light (the
standard library and `convertly_core.formats`): they run on every Tab.
"""

import os
import sys

from convertly_cli.completion import fast
from convertly_cli.completion.words import COMPLETE_VAR

# The exit status for "a required tool is missing" (see `convertly_cli.common.exit_codes`); written
# out because that module belongs to the app, which cannot be imported here.
MISSING_PACKAGE_STATUS = 5


def main(args: list[str] | None = None) -> None:
    """Console entry point."""
    instruction = os.environ.get(COMPLETE_VAR, "")
    if args is None and instruction:
        text = fast.answer(instruction, os.environ)
        data = None if text is None else _encoded(text)
        if data is not None:
            sys.stdout.buffer.write(data)
            sys.stdout.flush()
            return
    try:
        from convertly_cli import app
    except ModuleNotFoundError as exc:
        package = (exc.name or "").partition(".")[0]
        if not package or package.startswith("convertly_"):
            raise
        sys.stderr.write(
            f"convertly cannot start: the Python package '{package}' is missing. "
            "Reinstall it: make install-cli (from the repository), or uv sync in src/backend.\n"
        )
        raise SystemExit(MISSING_PACKAGE_STATUS) from None

    app.main(args)


def _encoded(text: str) -> bytes | None:
    """`text` as Click writes a completion: UTF-8 bytes, so Windows keeps bare LF line ends.

    None if it cannot be encoded (a lone surrogate from the command line); Click answers then.
    """
    try:
        return text.encode()
    except UnicodeEncodeError:
        return None


__all__ = ["main"]
