"""Lint the complete Redis Functions library with Selene."""

import subprocess
import tempfile
from pathlib import Path

from convertly_core.infra.functions import LIBRARY

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    """Write the joined library to a temporary file and lint it as one Lua program."""
    with tempfile.TemporaryDirectory(prefix="convertly-selene-") as directory:
        source = Path(directory) / "convertly.lua"
        source.write_text(LIBRARY.text, encoding="utf-8", newline="\n")
        subprocess.run(["selene", str(source)], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
