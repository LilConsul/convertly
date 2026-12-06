"""The `convertly` command group: `convert` is the default command."""

import sys
from typing import NoReturn, override

import click
import rich_click

from convertly_cli.commands.convert import convert
from convertly_cli.commands.formats import formats
from convertly_cli.exit_codes import epilog, exit_status
from convertly_core import __version__

GROUP_FLAGS = frozenset({"--help", "-h", "--version"})


def _wizard() -> NoReturn:
    """Placeholder until the interactive wizard exists."""
    raise NotImplementedError("wizard arrives in a later task")


def no_arguments(ctx: click.Context) -> NoReturn:
    """Bare `convertly`: the wizard in a terminal, otherwise the help and exit 2."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        _wizard()
    click.echo(ctx.get_help())
    ctx.exit(exit_status("usage"))


class DefaultGroup(rich_click.RichGroup):
    """A group that runs `default_command` when the first argument is not a command."""

    default_command = "convert"

    @override
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        if not args:
            no_arguments(ctx)
        if args[0] not in self.commands and args[0] not in GROUP_FLAGS:
            args = [self.default_command, *args]
        return super().parse_args(ctx, args)


@click.group(
    cls=DefaultGroup,
    help="Convertly: a simple way of converting files.",
    epilog=epilog(),
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(__version__, "--version", message="%(version)s")
def cli() -> None:
    """Convertly command group."""


@cli.command()
def version() -> None:
    """Show the convertly version."""
    click.echo(__version__)


cli.add_command(formats)
cli.add_command(convert)
