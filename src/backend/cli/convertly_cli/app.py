"""The `convertly` command group: `convert` is the default command."""

import logging
import os
import shlex
import sys
from typing import TYPE_CHECKING, NoReturn, override

import click
import rich_click

from convertly_cli.benchmark.command import benchmark
from convertly_cli.clip.command import clip
from convertly_cli.common.exit_codes import CliCode, epilog, exit_status
from convertly_cli.common.output import Failure, Mode, Printer, choose_mode, close_logging
from convertly_cli.compare.command import compare
from convertly_cli.completion import catalog, values
from convertly_cli.completion.command import completion
from convertly_cli.completion.words import COMPLETE_VAR
from convertly_cli.convert import prompts, suggest
from convertly_cli.convert.command import convert, converter_of
from convertly_cli.docs.command import docs
from convertly_cli.doctor.command import doctor
from convertly_cli.formats.command import formats
from convertly_cli.info.command import info
from convertly_cli.install.command import install, uninstall
from convertly_cli.integrate import installed
from convertly_cli.integrate.command import integrate
from convertly_core import __version__

# The registry imports this module the first time a run needs the converters, and nothing else
# does: finding it in sys.modules means this run already paid for them, so rebuilding Tab's
# catalog costs ~3 ms. Runs that never needed them (`version`, `--help`) skip it and stay fast.
_CONVERTERS = "convertly_core.converters"

if TYPE_CHECKING:
    from collections.abc import Sequence

    from click.shell_completion import CompletionItem

logger = logging.getLogger(__name__)
# Records logged outside a run (before configure_logging or after close_logging) stay silent
# instead of reaching logging's last-resort stderr handler.
logging.getLogger("convertly_cli").addHandler(logging.NullHandler())


def no_arguments(ctx: click.Context) -> NoReturn:
    """Bare `convertly`: the wizard in a terminal, otherwise the help and exit 2."""
    if not prompts.is_interactive():
        click.echo(ctx.get_help())
        ctx.exit(exit_status(CliCode.USAGE))
    argv = prompts.wizard(frozenset(cli.commands))
    cli.main(args=argv, prog_name="convertly", standalone_mode=False)
    click.echo(f"Next time: convertly {shlex.join(argv)}")
    ctx.exit(0)


class DefaultGroup(rich_click.RichGroup):
    """A group that runs `default_command` when the first argument is not a command."""

    default_command = "convert"

    @override
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        # Shell completion parses with resilient_parsing and must never start the wizard.
        if not args:
            if not ctx.resilient_parsing:
                no_arguments(ctx)
        elif args[0] not in self.commands and args[0] not in _group_flags(self, ctx):
            args = [self.default_command, *args]
        return super().parse_args(ctx, args)

    @override
    def shell_complete(self, ctx: click.Context, incomplete: str) -> list[CompletionItem]:
        """Subcommands, and paths too: a bare FILE runs `convert`."""
        items = super().shell_complete(ctx, incomplete)
        return items if incomplete.startswith("-") else [*items, *values.paths(incomplete)]


def _group_flags(group: click.Group, ctx: click.Context) -> frozenset[str]:
    """Every flag the group itself defines (`--help`, `-h`, `--version`), so none is taken as FILE."""
    return frozenset(name for p in group.get_params(ctx) for name in (*p.opts, *p.secondary_opts))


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
cli.add_command(compare)
cli.add_command(benchmark)
cli.add_command(doctor)
cli.add_command(docs)
cli.add_command(info)
cli.add_command(convert)
cli.add_command(clip)
cli.add_command(completion)
cli.add_command(install)
cli.add_command(uninstall)
cli.add_command(integrate)


def _requested_mode(args: Sequence[str]) -> Mode:
    """The output mode from the raw arguments, for errors raised before the command runs."""
    return choose_mode(
        json="--json" in args,
        quiet=any(a in ("-q", "--quiet") for a in args),
        no_color="--no-color" in args,
        isatty=sys.stdout.isatty(),
        env=os.environ,
    )


def _refresh_completion_cache() -> None:
    """Keep Tab's catalog current when this run loaded the converters, or answered a Tab.

    A Tab gets here only when the fast path could not answer (often: no catalog yet), so it
    writes one. A run that never needed the converters (`version`, `--help`) stays as fast.
    """
    if _CONVERTERS in sys.modules or os.environ.get(COMPLETE_VAR, ""):
        catalog.refresh(cli)


def _refresh_menu() -> None:
    """Keep an installed right-click menu current when this run loaded the converters."""
    if _CONVERTERS in sys.modules:
        installed.refresh()


def after_run() -> None:
    """End a run: close logging, then refresh Tab's catalog and the right-click menu.

    It runs after the command's result is decided, so it never raises, not even on Ctrl+C.
    """
    for step in (close_logging, _refresh_completion_cache, _refresh_menu):
        try:
            step()
        except Exception, KeyboardInterrupt:
            logger.debug("could not finish the run", exc_info=True)


def main(args: list[str] | None = None) -> None:
    """Console entry point: run `cli`; anything that escapes it is rendered in the command's mode."""
    printer = Printer(_requested_mode(sys.argv[1:] if args is None else args))
    try:
        code = cli.main(args=args, prog_name="convertly", standalone_mode=False)
    except click.Abort, KeyboardInterrupt:
        printer.fail(Failure(CliCode.INTERRUPTED, "Interrupted.", [], [], None))
    except click.UsageError as err:
        printer.fail(suggest.from_click(err, None if err.ctx is None else converter_of(err.ctx)))
    except Exception as err:
        logger.exception("unexpected error")
        printer.fail(Failure(CliCode.ERROR, f"unexpected error: {err}", [], [], None))
    finally:
        # After the except blocks, so the logged exception still reaches the log handlers.
        after_run()
    sys.exit(code if isinstance(code, int) else 0)
