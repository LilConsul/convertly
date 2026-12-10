"""Tab completion: the values offered, and the `completion` command.

This package imports nothing, so the fast path (`fast.py`) loads without Click. `command.py`
imports `bash` and `powershell`, which registers them with Click.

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
