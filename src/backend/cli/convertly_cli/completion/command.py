"""`convertly completion`: print or install the tab completion script for a shell."""

import os
import sys
from typing import TYPE_CHECKING

import click
import rich_click
from click.shell_completion import get_completion_class

from convertly_cli.common.output import Failure, Printer, choose_mode

if TYPE_CHECKING:
    from collections.abc import Mapping

SHELLS: tuple[str, ...] = ("bash", "zsh", "fish", "powershell")
PROG_NAME = "convertly"
COMPLETE_VAR = "_CONVERTLY_COMPLETE"
# Click's zsh script calls `compdef`, which only exists once compinit has run.
_ZSH_PREAMBLE = "(( $+functions[compdef] )) || { autoload -Uz compinit && compinit }\n"


def detect_shell(env: Mapping[str, str], *, windows: bool) -> str | None:
    """The user's shell from `$SHELL`; PowerShell on Windows when `$SHELL` is unset."""
    path = env.get("SHELL", "")
    if path == "":
        return "powershell" if windows else None
    name: str = path.replace("\\", "/").rpartition("/")[2].removesuffix(".exe")
    return name if name in SHELLS else None


def script(shell: str, root: click.Command) -> str:
    """The completion script for `shell`, for the `convertly` command `root`."""
    cls = get_completion_class(shell)
    if cls is None:
        raise ValueError(f"no completion class for {shell}")
    source = cls(root, {}, PROG_NAME, COMPLETE_VAR).source()
    return _ZSH_PREAMBLE + source if shell == "zsh" else source


def printer_for(*, as_json: bool) -> Printer:
    """A printer in the mode the flags and the terminal ask for."""
    mode = choose_mode(
        json=as_json, quiet=False, no_color=False, isatty=sys.stdout.isatty(), env=os.environ
    )
    return Printer(mode)


def resolve_shell(shell: str | None, printer: Printer) -> str:
    """The shell named on the command line, else the detected one; a usage error if neither."""
    found = shell or detect_shell(os.environ, windows=os.name == "nt")
    if found is None:
        printer.fail(
            Failure(
                "usage",
                "cannot tell which shell you use",
                [],
                list(SHELLS),
                f"Name it: convertly completion show {'|'.join(SHELLS)}",
            )
        )
    return found


shell_argument = click.argument("shell", type=click.Choice(SHELLS), required=False)


@click.group(cls=rich_click.RichGroup)
def completion() -> None:
    """Tab completion for bash, zsh, fish and PowerShell."""


@completion.command()
@shell_argument
@click.pass_context
def show(ctx: click.Context, shell: str | None) -> None:
    """Print the completion script for SHELL (detected when left out)."""
    name = resolve_shell(shell, printer_for(as_json=False))
    click.echo(script(name, ctx.find_root().command), nl=False)
