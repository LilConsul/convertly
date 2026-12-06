"""`convertly convert`: convert one file. Converter options are generated from the converter's fields."""

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

import click
import rich_click

from convertly_cli import suggest
from convertly_cli.options import converter_options, takes_value, user_set
from convertly_cli.output import Failure, Outcome, Printer, choose_mode, output_options, progress
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.errors import ConvertlyError
from convertly_core.formats import detect_format
from convertly_core.framework import registry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.converter import Converter

TARGET_MISSING = "\0"  # flag_value of a bare -t: the target was not given
CONVERTER_KEY = "convertly.converter"
FILE_KEY = "convertly.file"
UNKNOWN_KEY = "convertly.unknown"  # first option-like argument no converter takes, if any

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


def _first_unknown(args: Sequence[str], own: frozenset[str]) -> str | None:
    """The first option-like argument that neither `convert` (`own`) nor any converter takes."""
    for arg in args:
        if arg == "--":
            return None
        if not _is_option_like(arg):
            continue
        name = arg.partition("=")[0] if arg.startswith("--") else arg[:2]
        if name not in own and takes_value(name) is None:
            return name
    return None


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
        cls = _converter_class(_detect_source(scan.file), scan.target)
        ctx.meta[FILE_KEY] = scan.file
        ctx.meta[CONVERTER_KEY] = cls
        ctx.meta[UNKNOWN_KEY] = _first_unknown(args, self._own_names())
        if cls is None:
            # Parse leniently: the core reports the unsupported pair, which comes first.
            ctx.ignore_unknown_options = True
            ctx.allow_extra_args = True
        return super().parse_args(ctx, args)

    def _own_names(self) -> frozenset[str]:
        """Every flag `convert` defines itself, help included."""
        names = {name for p in self.params for name in (*p.opts, *p.secondary_opts)}
        return frozenset(names | {"-h", "--help"})

    @override
    def get_params(self, ctx: click.Context) -> list[click.Parameter]:
        params = super().get_params(ctx)
        cls = ctx.meta.get(CONVERTER_KEY)
        if cls is None:
            return params
        return [*params, *converter_options(cls)]


def converter_of(ctx: click.Context) -> type[Converter] | None:
    """The converter the pre-scan found for this invocation, if it found one."""
    return cast("type[Converter] | None", ctx.meta.get(CONVERTER_KEY))


def _input(ctx: click.Context, bound: Path, printer: Printer) -> Path:
    """Step 1: FILE must be a file. Messages show the path as the user typed it."""
    scanned = ctx.meta.get(FILE_KEY)
    shown = str(bound) if scanned is None else scanned
    path = Path(shown)
    if path.is_dir():
        printer.fail(Failure("invalid_input", f"{shown} is a folder, not a file", [], [], None))
    if path.is_file():
        return path
    # Lenient parsing binds an unknown option to FILE, so the file is missing for that reason.
    unknown = ctx.meta.get(UNKNOWN_KEY)
    if unknown is not None:
        printer.fail(suggest.unknown_option(None, unknown))
    return printer.fail(suggest.missing_file(shown))


def _source(path: Path, printer: Printer) -> str:
    try:
        return detect_format(path)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name))


def _converter(path: Path, target: str | None, printer: Printer) -> tuple[str, type[Converter]]:
    """Step 2: a target must be given, and it must name a registered pair."""
    source = _source(path, printer)
    if target is None or target == TARGET_MISSING:
        printer.fail(suggest.missing_target(path.name, source))
    try:
        cls = registry.find(source, target)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name, typed=target))
    return target, cls


def _options(ctx: click.Context, cls: type[Converter], printer: Printer) -> dict[str, object]:
    """Step 3: options the lenient parse kept aside are parsed against the converter's options."""
    options = user_set(ctx, cls)
    if not ctx.args:
        return options
    params: list[click.Parameter] = [*converter_options(cls)]
    parser = click.Command("convert", params=params)
    try:
        extra = parser.make_context("convert", list(ctx.args))
    except click.NoSuchOption as err:
        printer.fail(suggest.unknown_option(cls, err.option_name))
    except click.UsageError as err:
        printer.fail(suggest.from_click(err, cls))
    return {**options, **user_set(extra, cls)}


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
    printer = Printer(mode)
    path = _input(ctx, file, printer)
    name, cls = _converter(path, target, printer)
    options = _options(ctx, cls, printer)
    input_size = path.stat().st_size
    with progress(mode) as recorder:
        started = time.perf_counter()
        try:
            result = core_convert(
                path,
                name,
                options=options,
                out_dir=output_dir,
                overwrite=overwrite,
                options_are_strings=False,
                progress=recorder,
            )
        except ConvertlyError as err:
            printer.fail(suggest.failure_from(err, file_name=path.name, typed=name))
        seconds = time.perf_counter() - started
    printer.success(
        Outcome(
            result=result,
            src=path,
            input_size=input_size,
            output_size=result.output.stat().st_size,
            seconds=seconds,
            stages=recorder.stages,
        ),
        verbose=verbose,
    )
