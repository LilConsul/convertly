"""`convertly convert`: convert one file. Converter options are generated from the converter's fields."""

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, override

import click
import rich_click

from convertly_cli.errors import fail
from convertly_cli.options import converter_options, takes_value, user_set
from convertly_cli.output import Outcome, Printer, choose_mode, output_options, progress
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.errors import ConvertlyError, InvalidInputError
from convertly_core.formats import detect_format
from convertly_core.framework import registry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.converter import Converter

TARGET_MISSING = "\0"  # flag_value of a bare -t: the target was not given
CONVERTER_KEY = "convertly.converter"
SOURCE_KEY = "convertly.source"
FILE_KEY = "convertly.file"

_TARGET_OPTIONS = frozenset({"-t", "--to"})
_OWN_VALUE_OPTIONS = frozenset({"-o", "--output-dir", "--log-file"}) | _TARGET_OPTIONS


@dataclass(frozen=True, slots=True)
class Scan:
    """What the raw arguments say before Click parses them.

    `target_given` is True for a bare `-t` (no value).
    """

    file: str | None
    target: str | None
    target_given: bool


def _is_option_like(arg: str) -> bool:
    return len(arg) > 1 and arg.startswith("-")


def _takes_value(name: str) -> bool:
    if name in _OWN_VALUE_OPTIONS:
        return True
    return takes_value(name) is True


def _value_option(arg: str) -> tuple[str, str | None] | None:
    """The value option in `arg` and its attached value, or None if `arg` takes no value.

    `--to=png` -> ("--to", "png"); `-tpng` -> ("-t", "png"); `-t` -> ("-t", None);
    `-vo` -> ("-o", None): in a short cluster the first value option ends the cluster.
    """
    if arg.startswith("--"):
        name, eq, value = arg.partition("=")
        return (name, value if eq else None) if _takes_value(name) else None
    for i in range(1, len(arg)):
        name = f"-{arg[i]}"
        if _takes_value(name):
            return name, arg[i + 1 :] or None
    return None


def prescan(args: Sequence[str]) -> Scan:
    """Find FILE and the target in raw arguments, skipping every option's value."""
    file: str | None = None
    target: str | None = None
    target_given = False
    i = 0
    positional_only = False
    while i < len(args):
        arg = args[i]
        i += 1
        if positional_only or not _is_option_like(arg):
            file = arg if file is None else file
            continue
        if arg == "--":
            positional_only = True
            continue
        spec = _value_option(arg)
        if spec is None:
            continue
        name, attached = spec
        if name not in _TARGET_OPTIONS:
            if attached is None:
                i += 1
            continue
        if attached is not None:
            target, target_given = attached, False
        elif i < len(args) and not _is_option_like(args[i]):
            target, target_given = args[i], False
            i += 1
        else:
            target, target_given = None, True
    return Scan(file=file, target=target, target_given=target_given)


def _detect_source(file: str | None) -> str | None:
    if file is None or not Path(file).is_file():
        return None
    try:
        return detect_format(Path(file))
    except ConvertlyError, OSError:
        return None


def _converter_class(source: str | None, target: str | None) -> type[Converter] | None:
    if source is None or target is None:
        return None
    try:
        return registry.find(source, target)
    except ConvertlyError:
        return None


class ConvertCommand(rich_click.RichCommand):
    """Pre-scans the arguments so the converter's options are known before parsing."""

    @override
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        scan = prescan(args)
        source = _detect_source(scan.file)
        cls = _converter_class(source, scan.target)
        ctx.meta[FILE_KEY] = scan.file
        ctx.meta[SOURCE_KEY] = source
        ctx.meta[CONVERTER_KEY] = cls
        if cls is None:
            # Parse leniently: the core reports the unsupported pair, which comes first.
            ctx.ignore_unknown_options = True
            ctx.allow_extra_args = True
        return super().parse_args(ctx, args)

    @override
    def get_params(self, ctx: click.Context) -> list[click.Parameter]:
        params = super().get_params(ctx)
        cls = ctx.meta.get(CONVERTER_KEY)
        if cls is None:
            return params
        return [*params, *converter_options(cls)]


def _target_name(target: str | None) -> str:
    if target is None or target == TARGET_MISSING:
        raise click.UsageError("--to needs a format, e.g. --to jpg.")
    return target


def _input_file(ctx: click.Context, bound: Path) -> Path:
    """FILE as the pre-scan found it. Lenient parsing may bind an unknown option to FILE."""
    scanned = ctx.meta.get(FILE_KEY)
    return bound if scanned is None else Path(scanned)


def _check_input(file: Path) -> None:
    if not file.is_file():
        fail(InvalidInputError(f"{file.name} not found"))


def _reject_leftovers(ctx: click.Context, file: Path, target: str) -> None:
    """Arguments no converter option claimed. An unknown pair is reported first, as the core does."""
    if not ctx.args:
        return
    if ctx.meta.get(CONVERTER_KEY) is None:
        try:
            registry.find(detect_format(file), target)
        except ConvertlyError as err:
            fail(err)
    raise click.UsageError(f"Unexpected arguments: {' '.join(ctx.args)}")


@click.command(cls=ConvertCommand)
@click.argument("file", type=click.Path(path_type=Path))
@click.option(
    "-t",
    "--to",
    "target",
    is_flag=False,
    flag_value=TARGET_MISSING,
    default=None,
    help="Target format, e.g. jpg.",
)
@click.option("-o", "--output-dir", type=click.Path(path_type=Path), help="Where to write.")
@click.option("--overwrite", is_flag=True, help="Replace an existing output file.")
@output_options
@click.pass_context
def convert(  # noqa: PLR0913 - one parameter per flag
    ctx: click.Context,
    *,
    file: Path,
    target: str | None,
    output_dir: Path | None,
    overwrite: bool,
    quiet: bool,
    verbose: bool,
    json: bool,
    log_file: Path | None,
    no_color: bool,
    **_converter_values: object,  # generated options; the user's ones come from `user_set`
) -> None:
    """Convert FILE to another format. Converter options are listed under their own heading."""
    del log_file  # logging setup arrives with --log-file support
    mode = choose_mode(
        json=json,
        quiet=quiet,
        no_color=no_color,
        isatty=sys.stdout.isatty(),
        env=os.environ,
    )
    file = _input_file(ctx, file)
    _check_input(file)
    name = _target_name(target)
    _reject_leftovers(ctx, file, name)
    cls = ctx.meta.get(CONVERTER_KEY)
    options = user_set(ctx, cls) if cls is not None else {}
    input_size = file.stat().st_size
    with progress(mode) as recorder:
        started = time.perf_counter()
        try:
            result = core_convert(
                file,
                name,
                options=options,
                out_dir=output_dir,
                overwrite=overwrite,
                options_are_strings=False,
                progress=recorder,
            )
        except ConvertlyError as err:
            fail(err)
        seconds = time.perf_counter() - started
    Printer(mode).success(
        Outcome(
            result=result,
            src=file,
            input_size=input_size,
            output_size=result.output.stat().st_size,
            seconds=seconds,
            stages=recorder.stages,
        ),
        verbose=verbose,
    )
