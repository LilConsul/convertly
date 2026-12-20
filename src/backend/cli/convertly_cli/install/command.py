"""`convertly install` and `uninstall`: download a program the converters need, or delete it."""

import json
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.output import Failure, Mode, Printer, printer_for, progress, safe_echo
from convertly_cli.install import installer
from convertly_cli.install.installer import PROGRAM, InstallError
from convertly_core.errors import ErrorCode
from convertly_core.framework.programs import Found, ProgramPathError, locate, managed_path

if TYPE_CHECKING:
    from pathlib import Path


@click.command(cls=rich_click.RichCommand)
@click.argument("program", required=False, type=click.Choice([PROGRAM]))
@click.option(
    "--force", is_flag=True, help="Install it even if it is on PATH or installed already."
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def install(program: str | None, *, force: bool, as_json: bool) -> None:
    """Install PROGRAM for convertly; without PROGRAM, list what can be installed.

    ffmpeg converts video. It is downloaded from PyPI into convertly's own folder, checked
    against a fixed checksum, and used only when there is none on PATH. PATH is not changed.
    `convertly uninstall ffmpeg` deletes it again.
    """
    if program is None and force:
        raise click.UsageError(f"--force needs a program: {PROGRAM}")
    printer = printer_for(as_json=as_json)
    if program is None:
        _list(printer)
        return
    try:
        _install(printer, force=force)
    except InstallError as err:
        printer.fail(Failure(ErrorCode.MISSING_TOOL, str(err), [], [], None))


@click.command(cls=rich_click.RichCommand)
@click.argument("program", type=click.Choice([PROGRAM]))
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
def uninstall(program: str, *, as_json: bool) -> None:
    """Delete the PROGRAM that `convertly install` downloaded.

    One that you installed yourself, on PATH or elsewhere, is never touched.
    """
    printer = printer_for(as_json=as_json)
    try:
        changed = installer.remove()
    except InstallError as err:
        printer.fail(Failure(ErrorCode.MISSING_TOOL, str(err), [], [], None))
    if changed:
        _load_converters()
    text = f"{program} uninstalled" if changed else "nothing to uninstall"
    _report(printer, text, None, changed)


def download(printer: Printer) -> Path:
    """Install the build for this system, showing the progress.

    Raises:
        InstallError: It could not be installed.
    """
    build = installer.build_for_this_system()
    if build is None:
        printer.fail(no_build())
    with progress(printer.mode) as recorder:
        return installer.install(build, progress=recorder)


def no_build() -> Failure:
    """The failure for a system without a build."""
    message = "there is no ffmpeg build for this system"
    return Failure(ErrorCode.MISSING_TOOL, message, [], [], installer.manual_hint())


def _load_converters() -> None:
    """Load the converters, so the end of the run refreshes Tab's catalog and the right-click menu.

    Both list only what can run here, and that just changed; see `app.after_run`.
    """
    import convertly_core.converters  # noqa: F401 - slow, and only a change needs it


def _located(printer: Printer) -> Found | None:
    try:
        return locate(PROGRAM)
    except ProgramPathError as err:
        printer.note(str(err))
        return None


def _install(printer: Printer, *, force: bool) -> None:
    found = _located(printer)
    if not force and found is not None and found.origin != "managed":
        where = "on PATH" if found.origin == "path" else "set by CONVERTLY_FFMPEG_PATH"
        _report(printer, f"ffmpeg is already {where}: {found.path}", found.path, changed=False)
        return
    build = installer.build_for_this_system()
    version = installer.installed_version()
    if not force and version is not None and build is not None and build.version == version:
        text = f"ffmpeg {version} is already installed"
        _report(printer, text, managed_path(PROGRAM), changed=False)
        return
    path = download(printer)
    _load_converters()
    _report(printer, f"ffmpeg {installer.installed_version()} installed", path, changed=True)
    if found is not None and found.origin == "path":
        printer.note(
            f"convertly uses the installed copy only when PATH has none: "
            f"the one on PATH still comes first ({found.path})"
        )


def _report(printer: Printer, text: str, path: Path | None, changed: bool) -> None:  # noqa: FBT001
    if printer.mode is not Mode.JSON:
        safe_echo(text)
        return
    body = {
        "program": PROGRAM,
        "version": installer.installed_version(),
        "path": None if path is None else str(path),
        "changed": changed,
    }
    safe_echo(json.dumps(body))


def _list(printer: Printer) -> None:
    problem: str | None = None
    found: Found | None = None
    try:
        found = locate(PROGRAM)
    except ProgramPathError as err:
        problem = str(err)
    managed = found is not None and found.origin == "managed"
    version = installer.installed_version() if managed else None
    if printer.mode is Mode.JSON:
        row = {
            "program": PROGRAM,
            "version": version,
            "path": None if found is None else str(found.path),
            "origin": None if found is None else found.origin,
        }
        safe_echo(json.dumps({"programs": [row]}))
        return
    match found:
        case None:
            text = problem or "not installed (convertly install ffmpeg)"
        case Found(origin="managed"):
            text = f"installed {version or '(unknown version)'}: {found.path}"
        case Found(origin="path"):
            text = f"on PATH: {found.path}"
        case _:
            text = f"set by CONVERTLY_FFMPEG_PATH: {found.path}"
    safe_echo(f"{PROGRAM}  {text}")
