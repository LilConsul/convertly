"""`convertly convert`: convert one file. Converter options are generated from the converter's fields."""

import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

import click
import rich_click

from convertly_cli.common.output import (
    Failure,
    Outcome,
    Printer,
    choose_mode,
    configure_logging,
    output_options,
    progress,
)
from convertly_cli.convert import prompts, suggest
from convertly_cli.convert.options import (
    converter_options,
    join_dimensions,
    takes_value,
    user_set,
)
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.engine.conversion import plan_conversion, validate_conversion
from convertly_core.errors import ConvertlyError
from convertly_core.formats import detect_format
from convertly_core.framework import registry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.converter import Converter

logger = logging.getLogger(__name__)
TARGET_MISSING = "\0"  # flag_value of a bare -t: the target was not given
CONVERTER_KEY = "convertly.converter"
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


def _flag_of(arg: str) -> str:
    """The flag an option-like argument names: `--qualty=80` -> `--qualty`, `-vtjpg` -> `-v`."""
    return arg.partition("=")[0] if arg.startswith("--") else arg[:2]


def _flag_names(params: Sequence[click.Parameter]) -> frozenset[str]:
    """Every flag the given parameters define, secondary `--no-x` names included."""
    return frozenset(name for p in params for name in (*p.opts, *p.secondary_opts))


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
        args = join_dimensions(args)
        scan = prescan(args)
        cls = _converter_class(_detect_source(scan.file), scan.target)
        ctx.meta[FILE_KEY] = scan.file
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


def converter_of(ctx: click.Context) -> type[Converter] | None:
    """The converter the pre-scan found for this invocation, if it found one."""
    return cast("type[Converter] | None", ctx.meta.get(CONVERTER_KEY))


def _outer_flags(ctx: click.Context) -> frozenset[str]:
    """Flags of the group above `convert` (`--version`, `--help`): never FILE, never a typo."""
    parent = ctx.parent
    return frozenset() if parent is None else _flag_names(parent.command.get_params(parent))


def _input(ctx: click.Context, bound: Path, printer: Printer) -> Path:
    """Step 1: FILE must be a file. Messages show the path as the user typed it."""
    scanned = ctx.meta.get(FILE_KEY)
    shown = str(bound) if scanned is None else scanned
    path = Path(shown)
    if path.is_dir():
        printer.fail(Failure("invalid_input", f"{shown} is a folder, not a file", [], [], None))
    if path.is_file():
        return path
    typo = _typo_before_file(ctx, str(bound), scanned)
    if typo is not None:
        printer.fail(suggest.unknown_option(None, typo, _outer_flags(ctx)))
    return printer.fail(suggest.missing_file(shown))


def _typo_before_file(ctx: click.Context, bound: str, scanned: str | None) -> str | None:
    """An unknown option typed before FILE, when lenient parsing bound it to FILE.

    Click binds FILE to the first positional token, so an unknown option before the real file
    shows up as the bound FILE, and the real file is the scanned one. An unknown option after
    the file leaves the bound FILE equal to the scanned one, and is not reported here.
    With no FILE at all (`--verison`), the scanned file is None and the bound value is the typo.
    """
    if bound == scanned or not _is_option_like(bound):
        return None
    flag = _flag_of(bound)
    own = _flag_names(ctx.command.params) | _outer_flags(ctx) | {"-h", "--help"}
    return flag if flag not in own and takes_value(flag) is None else None


def _source(path: Path, printer: Printer) -> str:
    try:
        return detect_format(path)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name))


def _stray_argument(args: Sequence[str]) -> str | None:
    """A word the lenient parse kept that no option takes: wrong whatever the converter.

    The value after an unknown option is skipped, so a typo like `--qualty 80` is still
    reported as an unknown option later, with its "did you mean".
    """
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if not _is_option_like(arg):
            return arg
        if "=" not in arg and takes_value(arg) is not False:
            i += 1
    return None


def _no_strays(ctx: click.Context, printer: Printer) -> None:
    """Report a stray word now, before the picker asks a question it would make pointless."""
    if (stray := _stray_argument(ctx.args)) is not None:
        hint = f"Try '{ctx.command_path} --help' for help."
        printer.fail(Failure("usage", f"Got unexpected extra argument ({stray})", [], [], hint))


def _parsed_options(args: Sequence[str], cls: type[Converter]) -> dict[str, object]:
    """The converter options in `args`, parsed strictly against `cls`; Click errors propagate."""
    parser = click.Command("convert", params=[*converter_options(cls)])
    return user_set(parser.make_context("convert", list(args)), cls)


def _try_target(
    args: Sequence[str], file_name: str, source: str, target: str
) -> tuple[int, Failure] | None:
    """None when the options in `args` fit `source` -> `target`, else how well and why not.

    The rank orders the failures by how much they say: 0 for a bad value of an option that
    applies to the target, 1 for an option that does not apply there, 2 for an option the
    converter does not have.
    """
    cls = registry.find(source, target)
    try:
        options = _parsed_options(args, cls)
    except click.NoSuchOption as err:
        return 2, suggest.unknown_option(cls, err.option_name)
    except click.UsageError as err:
        return 2, suggest.from_click(err, cls)
    try:
        validate_conversion(source, target, options)
    except ConvertlyError as err:
        rank = 0 if all(cls.applies(name, target) for name in options) else 1
        return rank, suggest.failure_from(err, file_name=file_name, typed=target, source=source)
    return None


def _fitting_targets(
    args: Sequence[str], file_name: str, source: str, printer: Printer
) -> list[str]:
    """Step 2a, with no target: the targets the typed options fit, checked before any question.

    When they fit none, the most telling failure is reported at once, so a bad `--resize` never
    waits behind the picker.
    """
    targets = suggest.available_targets(source)
    if not args:
        return targets
    fitting: list[str] = []
    failures: list[tuple[int, Failure]] = []
    for target in targets:
        if (failure := _try_target(args, file_name, source, target)) is None:
            fitting.append(target)
        else:
            failures.append(failure)
    if not fitting and failures:
        printer.fail(min(failures, key=lambda f: f[0])[1])
    return fitting


def _converter(
    path: Path, target: str | None, printer: Printer, *, can_prompt: bool, args: Sequence[str]
) -> tuple[str, type[Converter]]:
    """Step 2: a target must be given (or picked), and it must name a registered pair."""
    source = _source(path, printer)
    if target is None or target == TARGET_MISSING:
        fitting = _fitting_targets(args, path.name, source, printer)
        if not can_prompt or not fitting:
            printer.fail(suggest.missing_target(path.name, source))
        target = prompts.pick_target(path.name, source, fitting)
    try:
        cls = registry.find(source, target)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name, typed=target, source=source))
    return target, cls


def _options(ctx: click.Context, cls: type[Converter], printer: Printer) -> dict[str, object]:
    """Step 3: options the lenient parse kept aside are parsed against the converter's options."""
    options = user_set(ctx, cls)
    if not ctx.args:
        return options
    try:
        extra = _parsed_options(ctx.args, cls)
    except click.NoSuchOption as err:
        printer.fail(suggest.unknown_option(cls, err.option_name))
    except click.UsageError as err:
        printer.fail(suggest.from_click(err, cls))
    return {**options, **extra}


EXAMPLES = (
    "Examples:\n\n"
    "convertly photo.png -t jpg --quality 85\n\n"
    "convertly photo.png -t jpg -o out/\n\n"
    "convertly photo.png -t jpg --dry-run"
)


@click.command(cls=ConvertCommand, epilog=EXAMPLES)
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
@click.option("--dry-run", is_flag=True, help="Show what would be written, without writing it.")
@click.option(
    "--keep-times", is_flag=True, help="Give the result the source's access and modification times."
)
@click.option("--open", "open_", is_flag=True, help="Open the result when the conversion is done.")
@click.option("--reveal", is_flag=True, help="Show the result in the file manager when done.")
@output_options
@click.pass_context
def convert(  # noqa: PLR0913 - one parameter per flag
    ctx: click.Context,
    *,
    file: Path,
    target: str | None,
    output_dir: Path | None,
    overwrite: bool,
    dry_run: bool,
    keep_times: bool,
    open_: bool,
    reveal: bool,
    quiet: bool,
    verbose: bool,
    json: bool,
    log_file: Path | None,
    no_color: bool,
    **_converter_values: object,  # generated options; the user's ones come from `user_set`
) -> None:
    """Convert FILE to another format. Converter options are listed under their own heading."""
    mode = choose_mode(
        json=json,
        quiet=quiet,
        no_color=no_color,
        isatty=sys.stdout.isatty(),
        env=os.environ,
    )
    printer = Printer(mode)
    try:
        configure_logging(verbose=verbose, log_file=log_file)
    except OSError as err:
        printer.fail(
            Failure(
                "invalid_input", f"cannot open log file {log_file}: {err.strerror}", [], [], None
            )
        )
    path = _input(ctx, file, printer)
    # --json keeps stdout for the JSON object alone, so it never opens the picker (R8).
    can_prompt = prompts.is_interactive() and not json
    _no_strays(ctx, printer)
    name, cls = _converter(path, target, printer, can_prompt=can_prompt, args=ctx.args)
    options = _options(ctx, cls, printer)
    if dry_run:
        try:
            plan = plan_conversion(path, name, options, out_dir=output_dir, overwrite=overwrite)
        except ConvertlyError as err:
            printer.fail(suggest.failure_from(err, file_name=path.name, typed=name))
        printer.plan(plan)
        return
    logger.debug("converting %s to %s with %s", path, name, cls.__name__)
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
    logger.debug("converted %s in %.3f s, stages %s", path, seconds, recorder.stages)
    if keep_times:
        _keep_times(path, result.output)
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
    if open_ or reveal:
        click.launch(str(result.output), locate=reveal)


def _keep_times(source: Path, output: Path) -> None:
    """`--keep-times`: the result takes the source's access and modification times."""
    st = source.stat()
    os.utime(output, (st.st_atime, st.st_mtime))
