"""`convertly install` and `uninstall`: download a program the converters need, or delete it."""

import json
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.output import Failure, Mode, Printer, printer_for, progress, safe_echo
from convertly_cli.install import installer
from convertly_cli.install.installer import PROGRAMS, InstallError
from convertly_core.errors import ErrorCode
from convertly_core.framework.programs import Found, ProgramPathError, managed_path

if TYPE_CHECKING:
    from pathlib import Path


@click.command(cls=rich_click.RichCommand)
@click.argument("program", required=False, type=click.Choice(PROGRAMS))
@click.option(
    "--force", is_flag=True, help="Install it even if it is on PATH or installed already."
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def install(program: str | None, *, force: bool, as_json: bool) -> None:
    """Install PROGRAM for convertly; without PROGRAM, list what can be installed.

    Download ffmpeg for video from PyPI or Pandoc for documents from GitHub.
    Convertly checks the download and keeps its own copy without changing PATH.
    Use `convertly uninstall PROGRAM` to remove it.
    """
    if program is None and force:
        raise click.UsageError("--force needs a program: ffmpeg or pandoc")
    printer = printer_for(as_json=as_json)
    if program is None:
        _list(printer)
        return
    try:
        _install(printer, program, force=force)
    except InstallError as err:
        printer.fail(Failure(ErrorCode.MISSING_TOOL, str(err), [], [], None))


@click.command(cls=rich_click.RichCommand)
@click.argument("program", type=click.Choice(PROGRAMS))
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def uninstall(program: str, *, as_json: bool) -> None:
    """Delete the PROGRAM that `convertly install` downloaded.

    One that you installed yourself, on PATH or elsewhere, is never touched.
    """
    printer = printer_for(as_json=as_json)
    try:
        changed = installer.remove(program)
    except InstallError as err:
        printer.fail(Failure(ErrorCode.MISSING_TOOL, str(err), [], [], None))
    if changed:
        _load_converters()
    text = f"{program} uninstalled" if changed else "nothing to uninstall"
    _report(printer, program, text, None, changed)


def download(printer: Printer, program: str) -> Path:
    """Install the build for this system, showing the progress.

    Raises:
        InstallError: It could not be installed.
    """
    build = installer.build_for_this_system(program)
    if build is None:
        printer.fail(no_build(program))
    with progress(printer.mode) as recorder:
        return installer.install(build, progress=recorder)


def no_build(program: str) -> Failure:
    """The failure for a system without a build."""
    message = f"there is no {program} build for this system"
    return Failure(ErrorCode.MISSING_TOOL, message, [], [], installer.manual_hint(program))


def _load_converters() -> None:
    """Load the converters, so the end of the run refreshes Tab's catalog and the right-click menu.

    Both list only what can run here, and that just changed; see `app.after_run`.
    """
    import convertly_core.converters  # noqa: F401 - slow, and only a change needs it


def _located(printer: Printer, program: str) -> Found | None:
    try:
        return PROGRAMS[program].locate()
    except ProgramPathError as err:
        printer.note(str(err))
        return None


def _install(printer: Printer, program: str, *, force: bool) -> None:
    found = _located(printer, program)
    if not force and found is not None and found.origin != "managed":
        where = "on PATH" if found.origin == "path" else f"set by CONVERTLY_{program.upper()}_PATH"
        _report(
            printer,
            program,
            f"{program} is already {where}: {found.path}",
            found.path,
            changed=False,
        )
        return
    build = installer.build_for_this_system(program)
    version = installer.installed_version(program)
    if (
        not force
        and found is not None
        and version is not None
        and build is not None
        and build.version == version
    ):
        text = f"{program} {version} is already installed"
        _report(printer, program, text, managed_path(program), changed=False)
        return
    path = download(printer, program)
    _load_converters()
    _report(
        printer,
        program,
        f"{program} {installer.installed_version(program)} installed",
        path,
        changed=True,
    )
    if found is not None and found.origin == "path":
        printer.note(
            f"convertly uses the installed copy only when PATH has none: "
            f"the one on PATH still comes first ({found.path})"
        )


def _report(printer: Printer, program: str, text: str, path: Path | None, changed: bool) -> None:  # noqa: FBT001
    if printer.mode is not Mode.JSON:
        safe_echo(text)
        return
    body = {
        "program": program,
        "version": installer.installed_version(program),
        "path": None if path is None else str(path),
        "changed": changed,
    }
    safe_echo(json.dumps(body))


def _list(printer: Printer) -> None:
    rows = []
    for program, requirement in PROGRAMS.items():
        problem = requirement.missing_reason()
        found = requirement.locate() if problem is None else None
        version = (
            installer.installed_version(program) if found and found.origin == "managed" else None
        )
        if printer.mode is Mode.JSON:
            rows.append(
                {
                    "program": program,
                    "version": version,
                    "path": None if found is None else str(found.path),
                    "origin": None if found is None else found.origin,
                }
            )
            continue
        match found:
            case None:
                text = problem or "not installed"
                if text.startswith(f"{program} not found on PATH"):
                    text = f"not installed ({requirement.install_hint()})"
            case Found(origin="managed"):
                text = f"installed {version or '(unknown version)'}: {found.path}"
            case Found(origin="path"):
                text = f"on PATH: {found.path}"
            case _:
                text = f"set by CONVERTLY_{program.upper()}_PATH: {found.path}"
        safe_echo(f"{program}  {text}")
    if printer.mode is Mode.JSON:
        safe_echo(json.dumps({"programs": rows}))
