"""Run one of this package's PowerShell scripts: every one lives in a ``.ps1`` file, never in Python.

A module keeps its scripts in a ``ps1/`` folder next to it, like the services' ``lua/`` folders.
The script's text goes to PowerShell with `-Command`, not its path with `-File`: `-File` obeys the
execution policy, and a default Windows refuses to run any script file.
"""

import functools
import os
from importlib.resources import files
from pathlib import Path


@functools.cache
def script(package: str, name: str) -> str:
    """The text of ``ps1/{name}`` in `package`."""
    return (files(package) / "ps1" / name).read_text(encoding="utf-8")


def command(package: str, name: str) -> list[str]:
    """The program to start for ``ps1/{name}`` in `package`; give it data in its environment."""
    root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
    powershell = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script(package, name)]
