"""`convertly completion`: print or install the tab completion script for a shell."""

import json
import os
import sys
from typing import TYPE_CHECKING

import click
import rich_click
from click.shell_completion import get_completion_class

from convertly_cli.common.output import Failure, Printer, choose_mode

# Importing bash and powershell registers them with Click (bash replaces Click's own).
from convertly_cli.completion import bash, powershell  # noqa: F401 - registers them
from convertly_cli.completion import install as install_mod
from convertly_cli.completion.words import SHELLS

if TYPE_CHECKING:
    from collections.abc import Mapping

# The shells `show` and `install` accept. Each must have a Click completion class: bash, zsh
# and fish are Click's (bash replaced in `bash.py`), powershell is ours (`powershell.py`).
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
    complete = cls(root, {}, PROG_NAME, COMPLETE_VAR)
    source = complete.source()
    return _with_compinit(source, complete.func_name) if shell == "zsh" else source


def _with_compinit(source: str, func_name: str) -> str:
    """Load compinit right before Click's `compdef` call.

    Not at the top: `#compdef convertly` must stay on line 1, the only line compinit reads when
    the script is saved as a file on `$fpath`.
    """
    call = f"compdef {func_name} {PROG_NAME}"
    head, found, tail = source.partition(call)
    if not found:
        raise ValueError("Click's zsh script no longer calls compdef")
    indent = head[len(head.rstrip(" ")) :]
    return f"{head}{_ZSH_PREAMBLE}{indent}{found}{tail}"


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
    _warm_cache(ctx)


def _warm_cache(ctx: click.Context) -> None:
    """Write Tab's catalog now, so the first Tab after setting completion up is already fast."""
    from convertly_cli.completion import (
        catalog,  # catalog imports the converters; only these need it
    )

    root = ctx.find_root().command
    if isinstance(root, click.Group):
        catalog.refresh(root)


def _report(done: install_mod.Installed) -> None:
    click.echo(f"Wrote {done.script}")
    if done.hook_file is not None:
        if done.hook_added:
            click.echo(f"Added to {done.hook_file}: {done.hook_line}")
        else:
            click.echo(f"{done.hook_file} already loads it")
    reload = f". '{done.script}'" if done.shell == "powershell" else f"source {done.script}"
    click.echo(f"Restart your shell or run: {reload}")


@completion.command()
@shell_argument
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.pass_context
def install(ctx: click.Context, shell: str | None, *, as_json: bool) -> None:
    """Install the completion script for SHELL (detected when left out) and load it at start-up."""
    printer = printer_for(as_json=as_json)
    name = resolve_shell(shell, printer)
    try:
        done = install_mod.install(name, script(name, ctx.find_root().command))
    except install_mod.HookError as err:
        printer.fail(
            Failure(
                "error",
                str(err),
                [],
                [],
                f"Run 'convertly completion show {name}' and load it from your shell's start-up file.",
            )
        )
    except OSError as err:
        where = err.filename or "a completion file"
        printer.fail(
            Failure("invalid_input", f"cannot write {where}: {err.strerror}", [], [], None)
        )
    _warm_cache(ctx)
    if as_json:
        click.echo(
            json.dumps(
                {
                    "shell": done.shell,
                    "script": str(done.script),
                    "hook_file": None if done.hook_file is None else str(done.hook_file),
                    "hook_added": done.hook_added,
                }
            )
        )
        return
    _report(done)


@completion.command()
@shell_argument
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def uninstall(shell: str | None, *, as_json: bool) -> None:
    """Remove the completion script for SHELL (every shell when left out), its start-up line and Tab's cache."""
    from convertly_cli.completion import cache  # standard library only, imported on use

    printer = printer_for(as_json=as_json)
    removed: list[str] = []
    unhooked: list[str] = []
    for name in SHELLS if shell is None else [shell]:
        try:
            done = install_mod.uninstall(name)
        except OSError as err:
            where = err.filename or "a completion file"
            printer.fail(
                Failure("invalid_input", f"cannot change {where}: {err.strerror}", [], [], None)
            )
        removed += map(str, done.files)
        unhooked += map(str, done.unhooked)
    install_mod.remove_data_dir()
    cleared = [str(path) for path in cache.clear()]
    if as_json:
        click.echo(json.dumps({"removed": removed, "unhooked": unhooked, "cache": cleared}))
        return
    for path in removed:
        click.echo(f"Removed {path}")
    for path in unhooked:
        click.echo(f"Removed the convertly lines from {path}")
    if cleared:
        click.echo(f"Removed Tab's cache in {cache.cache_dir()}")
    if not (removed or unhooked or cleared):
        click.echo("Nothing to remove.")
