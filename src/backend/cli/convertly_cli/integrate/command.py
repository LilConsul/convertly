"""`convertly integrate`: add convertly to the file manager's right-click menu, or remove it."""

import json
from typing import TYPE_CHECKING, NoReturn

import click
import rich_click

from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import Failure, printer_for
from convertly_cli.integrate import installed
from convertly_core.errors import ErrorCode
from convertly_core.install_hint import reinstall_command

if TYPE_CHECKING:
    from convertly_cli.common.output import Printer
    from convertly_cli.integrate.installed import Integration


def _integration(printer: Printer) -> Integration:
    """This system's menu; a usage error where convertly has none."""
    found = installed.current()
    if found is None:
        message = "right-click integration supports only Windows and macOS for now"
        printer.fail(Failure(CliCode.USAGE, message, [], [], None))
    return found


def _fail_to_change(printer: Printer, err: OSError) -> NoReturn:
    # A failed rename names the temporary file first, then the real one; a registry error names none.
    what = err.filename2 or err.filename or "the right-click menu"
    message = f"cannot change {what}: {err.strerror or err}"
    printer.fail(Failure(ErrorCode.INVALID_INPUT, message, [], [], None))


@click.group(cls=rich_click.RichGroup)
def integrate() -> None:
    """Convert files from the right-click menu of Windows Explorer or macOS Finder."""


@integrate.command()
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def install(*, as_json: bool) -> None:
    """Add "Convert with Convertly" to the right-click menu, for your user only."""
    printer = printer_for(as_json=as_json)
    menu = _integration(printer)
    program = installed.program()
    if not program.is_file():
        hint = (
            f"Reinstall convertly: {reinstall_command()}. Then run 'convertly integrate install'."
        )
        printer.fail(Failure(ErrorCode.MISSING_TOOL, f"{program} is missing", [], [], hint))
    try:
        installed.install(menu)
    except installed.NothingToOfferError:
        message = "no converter can run here, so the menu would be empty: see 'convertly doctor'"
        printer.fail(Failure(ErrorCode.MISSING_TOOL, message, [], [], None))
    except OSError as err:
        _fail_to_change(printer, err)
    from convertly_cli.integrate.macos import MacMenu

    if isinstance(menu, MacMenu):
        if as_json:
            click.echo(json.dumps({"workflow": str(menu.bundle), "command": str(program)}))
            return
        click.echo('Added "Convert with Convertly…" to Finder\'s Quick Actions.')
        click.echo("Right-click files, then Quick Actions > Convert with Convertly…")
        click.echo("If it is not listed, turn it on in Quick Actions > Customize…")
        # Finder reads a workflow's images once per launch, so a new or changed icon needs a relaunch.
        click.echo(
            "If it shows a blank icon, relaunch Finder: Option-right-click Finder in the Dock > Relaunch"
        )
        return

    # Imported here: only an install needs the menu's contents.
    from convertly_cli.integrate.menu import build_menu

    extensions = sorted(build_menu())
    if as_json:
        click.echo(json.dumps({"extensions": extensions, "command": str(program)}))
        return
    count = len(extensions)
    click.echo(f'Added "Convert with Convertly" for {count} file type{"" if count == 1 else "s"}.')
    click.echo('On Windows 11 it is under "Show more options" (Shift+F10).')


@integrate.command()
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def uninstall(*, as_json: bool) -> None:
    """Remove "Convert with Convertly" from the right-click menu, with its record and log."""
    printer = printer_for(as_json=as_json)
    menu = _integration(printer)
    try:
        removed, kept = installed.uninstall(menu)
    except OSError as err:
        _fail_to_change(printer, err)
    if as_json:
        click.echo(json.dumps({"removed": removed}))
        return
    click.echo('Removed "Convert with Convertly".' if removed else "Nothing to remove.")
    if kept:
        verb, them = ("stays", "it") if len(kept) == 1 else ("stay", "them")
        printer.note(f"{', '.join(kept)} {verb}: a conversion is using {them}.")
