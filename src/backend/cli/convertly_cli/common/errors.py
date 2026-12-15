"""Wording a file error, and rendering a core error on stderr and leaving with its exit status."""

import sys
from typing import TYPE_CHECKING, NoReturn

import click

from convertly_cli.common.exit_codes import exit_status
from convertly_core.errors import ConvertlyError, InvalidOptionsError
from convertly_core.framework.options import kebab

if TYPE_CHECKING:
    from pathlib import Path


def cannot_read(path: Path, err: OSError) -> str:
    """Why `path` could not be read, for people."""
    return f"cannot read {path.name}: {err.strerror or err}"


def fail(err: ConvertlyError) -> NoReturn:
    """Print `err` (and its option problems) to stderr, then exit with its status."""
    click.echo(f"Error: {err}", err=True)
    if isinstance(err, InvalidOptionsError):
        for e in err.errors:
            loc = kebab("-".join(str(p) for p in e["loc"]))
            click.echo(f"  --{loc}: {e['msg']}", err=True)
    sys.exit(exit_status(err.code))
