"""Tab completion: the values offered, and the `completion` command.

Each shell needs a `ShellComplete` class (the script it sources, and how it reads the line and
prints the values). Click ships one for bash, zsh and fish; this package only adds what Click
lacks or gets wrong:

- bash: `bash.py` replaces Click's class, whose script drops the words when a path is offered.
- zsh: Click's class, with compinit loaded first (`command._with_compinit`).
- fish: Click's class unchanged, so there is no `fish.py`.
- powershell: `powershell.py`, since Click has none.

The values themselves (`values.py`) are shell-agnostic: Click calls the same `shell_complete`
callbacks for every shell, so a new converter or option shows up in all four at once.
"""

# Importing these registers their shells with Click (bash overrides Click's own).
from convertly_cli.completion import bash, powershell

__all__ = ["bash", "powershell"]
