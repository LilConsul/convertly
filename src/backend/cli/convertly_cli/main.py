"""Entry point: `convertly` runs `main`.

A Tab request is answered from the cached catalog (`completion/fast.py`) before the app is
imported, which is what makes Tab fast. Everything else, and any Tab the fast path is unsure of,
runs the group defined in `convertly_cli.app`. Module-level imports here must stay light (the
standard library and `convertly_core.formats`): they run on every Tab.
"""

import os
import sys
from typing import TYPE_CHECKING

from convertly_cli.completion import fast

if TYPE_CHECKING:
    from convertly_cli.app import cli

COMPLETE_VAR = "_CONVERTLY_COMPLETE"


def main(args: list[str] | None = None) -> None:
    """Console entry point."""
    instruction = os.environ.get(COMPLETE_VAR, "")
    if args is None and instruction:
        text = fast.answer(instruction, os.environ)
        data = None if text is None else _encoded(text)
        if data is not None:
            sys.stdout.buffer.write(data)
            sys.stdout.flush()
            sys.exit(0)
    from convertly_cli import app

    app.main(args)


def _encoded(text: str) -> bytes | None:
    """`text` as Click writes a completion: UTF-8 bytes, so Windows keeps bare LF line ends.

    None if it cannot be encoded (a lone surrogate from the command line); Click answers then.
    """
    try:
        return text.encode()
    except UnicodeEncodeError:
        return None


def __getattr__(name: str) -> object:
    """`cli` loads the app on first use, so `from convertly_cli.main import cli` still works."""
    if name == "cli":
        from convertly_cli.app import cli

        return cli
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)


__all__ = ["cli", "main"]
