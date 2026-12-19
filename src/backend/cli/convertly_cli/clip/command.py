"""`convertly clip`: convert the image on the clipboard and put the result back there."""

import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, override

import click
import rich_click

from convertly_cli.clip import clipboard
from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import (
    Failure,
    Printer,
    choose_mode,
    configure_logging,
    output_options,
)
from convertly_cli.completion import values
from convertly_cli.completion.cache import cache_dir
from convertly_cli.convert import prompts
from convertly_cli.convert.command import (
    CONVERTER_KEY,
    PRINTER_KEY,
    SOURCE_KEY,
    TARGET_KEY,
    TARGET_MISSING,
    ConvertCommand,
    convert_one,
    converter_class,
    converter_for,
    no_strays,
    prescan,
    render_file_name,
    typed_options,
)
from convertly_cli.convert.options import join_dimensions
from convertly_core.errors import ErrorCode

if TYPE_CHECKING:
    from convertly_cli.common.output import Outcome

_SOURCE: Final = "png"  # `read_image` saves whatever was copied as a PNG

EXAMPLES = (
    "Examples:\n\n"
    "convertly clip -t png\n\n"
    "convertly clip -t jpg --quality 80\n\n"
    "convertly clip -t webp --name screenshot"
)


@dataclass(frozen=True, slots=True)
class _Save:
    """Where the result is written, and under what name."""

    folder: Path
    name: str | None
    overwrite: bool


class ClipCommand(ConvertCommand):
    """`convert`'s generated options, with the clipboard's image in place of FILE."""

    @override
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Find the converter of `-t`; without one, parse leniently like `convert`."""
        args = join_dimensions(args)
        target = prescan(args).target
        cls = converter_class(_SOURCE, target)
        ctx.meta[SOURCE_KEY] = _SOURCE
        ctx.meta[TARGET_KEY] = target
        ctx.meta[CONVERTER_KEY] = cls
        if cls is None:
            ctx.ignore_unknown_options = True
            ctx.allow_extra_args = True
        return rich_click.RichCommand.parse_args(self, ctx, args)


@click.command(cls=ClipCommand, epilog=EXAMPLES)
@click.option(
    "-t",
    "--to",
    "target",
    is_flag=False,
    flag_value=TARGET_MISSING,
    default=None,
    shell_complete=values.targets,
    help="Target format, e.g. png.",
)
@click.option(
    "-o",
    "--output-dir",
    type=click.Path(path_type=Path),
    help="Also save the result in this folder.",
)
@click.option(
    "--name",
    "name_template",
    metavar="NAME",
    help="Also save the result, under this name, e.g. screenshot; in the current folder without -o.",
)
@click.option("--overwrite", is_flag=True, help="Replace an existing output file.")
@click.option("--open", "open_", is_flag=True, help="Open the result when the conversion is done.")
@output_options
@click.pass_context
def clip(  # noqa: PLR0913 - one parameter per flag
    ctx: click.Context,
    *,
    target: str | None,
    output_dir: Path | None,
    name_template: str | None,
    overwrite: bool,
    open_: bool,
    quiet: bool,
    verbose: bool,
    json: bool,
    log_file: Path | None,
    no_color: bool,
    **_converter_values: object,  # generated options; the user's ones come from `typed_options`
) -> None:
    """Convert the copied image and put the result back on the clipboard (Windows and macOS).

    A PNG comes back as an image to paste, any other format as a copied file.
    With -o or --name the result is saved as a file too.
    Add -t to --help to see the options of that conversion.
    """
    mode = choose_mode(
        json=json, quiet=quiet, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    printer = Printer(mode)
    ctx.meta[PRINTER_KEY] = printer
    try:
        configure_logging(verbose=verbose, log_file=log_file)
    except OSError as err:
        message = f"cannot open log file {log_file}: {err.strerror}"
        printer.fail(Failure(ErrorCode.INVALID_INPUT, message, [], [], None))
    if not clipboard.supported():
        message = "clip works only on Windows and macOS"
        printer.fail(Failure(CliCode.USAGE, message, [], [], None))
    no_strays(ctx, printer)

    kept = cache_dir() / "clip"
    kept.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=kept))
    saved = output_dir is not None or name_template is not None
    save = _Save((output_dir or Path()) if saved else folder, name_template, overwrite)
    copied = False
    try:
        can_prompt = prompts.is_interactive() and not json
        outcome = _convert(ctx, folder, target, printer, save=save, can_prompt=can_prompt)
        as_image = outcome.result.target_format == "png" and not outcome.result.files
        _copy(outcome.result.output.absolute(), printer, as_image=as_image, saved=saved)
        copied = True
    finally:
        _clean(kept, folder, copied=copied, saved=saved)
    printer.success(outcome, verbose=verbose)
    printer.note(f"The result is on the clipboard, as {'an image' if as_image else 'a file'}.")
    if open_:
        click.launch(str(outcome.result.output.absolute()))


def _clean(kept: Path, folder: Path, *, copied: bool, saved: bool) -> None:
    """Delete the results in `kept` that nobody can paste any more.

    A copied file is read when it is pasted, so the last result stays until the next one. A failed
    run leaves the one before it, and a saved result needs no copy here.
    """
    for old in kept.iterdir():
        if (copied and saved) or (old != folder) is copied:
            shutil.rmtree(old, ignore_errors=True)


def _convert(  # noqa: PLR0913 - everything after `printer` is keyword-only
    ctx: click.Context,
    folder: Path,
    target: str | None,
    printer: Printer,
    *,
    save: _Save,
    can_prompt: bool,
) -> Outcome:
    """Convert the copied image as `save` says; `folder` holds the image meanwhile."""
    with tempfile.TemporaryDirectory(dir=folder, ignore_cleanup_errors=True) as source:
        try:
            image = clipboard.read_image(Path(source))
        except clipboard.ClipboardError as err:
            printer.fail(Failure(ErrorCode.INVALID_INPUT, str(err), [], [], err.hint))
        target, cls = converter_for(image, target, printer, can_prompt=can_prompt, args=ctx.args)
        options = typed_options(ctx, cls, printer)
        return convert_one(
            image,
            target,
            options,
            printer,
            out_dir=save.folder,
            overwrite=save.overwrite,
            name=render_file_name(save.name, image, target, printer),
            can_prompt=can_prompt,
        )


def _copy(path: Path, printer: Printer, *, as_image: bool, saved: bool) -> None:
    try:
        clipboard.write(path, as_image=as_image)
    except clipboard.ClipboardError as err:
        hint = f"It is saved as {path}" if saved else err.hint
        printer.fail(Failure(CliCode.ERROR, str(err), [], [], hint))
