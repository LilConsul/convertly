"""Ask, in the middle of a conversion, whether to download the program it needs."""

from typing import TYPE_CHECKING

import click

from convertly_cli.common.output import Failure, Mode
from convertly_cli.convert import prompts
from convertly_cli.install import installer
from convertly_cli.install.command import download
from convertly_cli.install.installer import InstallError
from convertly_core.errors import ErrorCode
from convertly_core.framework import catalog

if TYPE_CHECKING:
    from collections.abc import Iterable

    from convertly_cli.common.output import Printer
    from convertly_cli.install.builds import Build
    from convertly_core.framework.converter import Converter


def allowed(printer: Printer, *, can_prompt: bool) -> bool:
    """True if the user can be asked: with a terminal, and neither --json nor --quiet."""
    return can_prompt and printer.mode not in (Mode.JSON, Mode.QUIET)


def ensure(classes: Iterable[type[Converter]], printer: Printer, *, can_prompt: bool) -> None:
    """Offer ffmpeg, once, if it is all that one of `classes` needs to run here.

    After a "no", and where it may not ask, it does nothing: the conversion then fails with the
    usual error, which names `convertly install ffmpeg`.
    """
    if not allowed(printer, can_prompt=can_prompt):
        return
    if not any(catalog.installable(cls) for cls in classes):
        return
    build = installer.build_for_this_system()
    if build is None or not _confirm(build):
        return
    try:
        download(printer)
    except InstallError as err:
        printer.fail(Failure(ErrorCode.MISSING_TOOL, str(err), [], [], None))


def _confirm(build: Build) -> bool:
    click.echo("ffmpeg is needed for video and was not found on PATH.", err=True)
    size = installer.download_size(build)
    return prompts.confirm(f"Download it now ({size}, GPL build from PyPI)?")
