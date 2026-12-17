"""The window behind "Other...": `convert` asks for the format, then the window waits for Enter.

`windowless` starts it as `python -m convertly_cli.integrate.console LIST`, in a new console.
"""

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import cast


def main(argv: list[str] | None = None) -> None:
    """Convert the files in LIST, a JSON list that is read and deleted; always wait at the end."""
    try:
        _run(Path((sys.argv[1:] if argv is None else argv)[0]))
    except SystemExit:
        pass  # `convertly` has said how it went
    except KeyboardInterrupt:
        return
    except Exception as error:  # noqa: BLE001 - the window would close before anyone could read it
        sys.stderr.write(f"Error: unexpected error: {error or type(error).__name__}\n")
    # Ctrl+C, or no stdin to read from (closed or None)
    with contextlib.suppress(KeyboardInterrupt, EOFError, OSError, RuntimeError, ValueError):
        input("\nPress Enter to close this window.")


def _run(listed: Path) -> None:
    """Run `convertly convert` on the files in `listed`, from the home folder."""
    try:
        files = cast("list[str]", json.loads(listed.read_text(encoding="utf-8")))
    finally:
        with contextlib.suppress(OSError):  # a leftover temporary file harms nobody
            listed.unlink()
    # Settings are read from the working directory, and the clicked folder must not set any.
    os.chdir(Path.home())
    sys.argv = ["convertly", *files]  # what the rerun hint of a batch repeats
    from convertly_cli import main as entry

    entry.main(["convert", "--literal", "--", *files])


if __name__ == "__main__":
    main()
