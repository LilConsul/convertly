"""Entry point: `convertly` runs `main`, which runs the group defined in `convertly_cli.app`."""

from convertly_cli.app import cli, main

__all__ = ["cli", "main"]
