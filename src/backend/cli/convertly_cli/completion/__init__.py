"""Tab completion: the values offered, and the `completion` command."""

# Importing these registers their shells with Click.
from convertly_cli.completion import bash, powershell

__all__ = ["bash", "powershell"]
