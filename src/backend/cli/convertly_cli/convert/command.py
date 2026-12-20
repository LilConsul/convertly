"""`convertly convert`: convert files. Converter options are generated from the converter's fields."""

import json as json_module
import logging
import os
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast, override

import click
import rich_click

from convertly_cli.common import notify as notifier
from convertly_cli.common.detection import detect_source
from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import (
    Failure,
    Mode,
    Outcome,
    Printer,
    choose_mode,
    configure_logging,
    output_options,
    progress,
    safe_echo,
)
from convertly_cli.completion import values
from convertly_cli.convert import notices, prompts, runner, suggest, undo
from convertly_cli.convert.download import fetch, is_url, url_name
from convertly_cli.convert.help import option_panels, write_options
from convertly_cli.convert.inputs import is_batch
from convertly_cli.convert.options import (
    converter_options,
    join_dimensions,
    takes_value,
    user_set,
)
from convertly_cli.install import offer
from convertly_core.core_settings import core_settings
from convertly_core.engine.batch import check_name_template, render_name
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.engine.conversion import plan_conversion, validate_conversion
from convertly_core.errors import ConvertlyError, ErrorCode, PasswordRequired, SkipCode
from convertly_core.formats import detect_format
from convertly_core.framework import registry
from convertly_core.framework.models import ConversionResult

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from convertly_core.engine import ExistingPolicy
    from convertly_core.engine.conversion import ConversionPlan
    from convertly_core.framework.converter import Converter

logger = logging.getLogger(__name__)
TARGET_MISSING = "\0"  # flag_value of a bare -t: the target was not given
CONVERTER_KEY = "convertly.converter"
SOURCE_KEY = "convertly.source"  # the format of the one FILE, when it can be told
TARGET_KEY = "convertly.target"  # the target as typed
FILE_KEY = "convertly.file"
BATCH_KEY = "convertly.batch"
LINK_KEY = "convertly.link"  # the files as typed, when one of them is a link
PRINTER_KEY = "convertly.printer"
TYPO_KEY = "convertly.typo"  # an unknown option in what would be a batch

_TARGET_OPTIONS = frozenset({"-t", "--to"})


@dataclass(frozen=True, slots=True)
class Scan:
    """What the raw arguments say before Click parses them.

    `target_given` is True for a bare `-t` (no value). `unknown_option` is True when an option
    neither `convert` nor any converter has was typed (a typo, whose value may look like a FILE).
    `typo_values` counts the FILE words right after such an option, which may be its value.
    """

    files: tuple[str, ...]
    target: str | None
    target_given: bool
    unknown_option: bool = False
    typo_values: int = 0

    @property
    def several_beside_typos(self) -> bool:
        """An unknown option, and several FILE words even if each typo took the word after it."""
        return self.unknown_option and len(self.files) - self.typo_values > 1


def _is_option_like(arg: str) -> bool:
    return len(arg) > 1 and arg.startswith("-")


@cache
def _own_options() -> dict[str, bool]:
    """`convert`'s own flags and `-h`/`--help`, each with whether it takes a value."""
    own: dict[str, bool] = {"-h": False, "--help": False}
    for param in convert.params:
        if isinstance(param, click.Option):
            for flag in (*param.opts, *param.secondary_opts):
                own[flag] = not param.is_flag
    return own


def _takes_value(name: str) -> bool | None:
    """Whether option `name` takes a value: `convert`'s own, or any converter's; None if unknown."""
    own = _own_options().get(name)
    return own if own is not None else takes_value(name)


def _is_unknown(arg: str) -> bool:
    """Whether option `arg` names a flag neither `convert` nor any converter has.

    In a short cluster the flags are read up to the first one that takes a value (the rest is
    its value): `-vx` is unknown, `-ox` is `-o` with the value `x`.
    """
    if arg.startswith("--"):
        return _takes_value(arg.partition("=")[0]) is None
    for char in arg[1:]:
        known = _takes_value(f"-{char}")
        if known is None:
            return True
        if known:
            return False
    return False


def _value_option(arg: str) -> tuple[str, str | None] | None:
    """The value option in `arg` and its attached value, or None if `arg` takes no value.

    `--to=png` -> ("--to", "png"); `-tpng` -> ("-t", "png"); `-t` -> ("-t", None);
    `-vo` -> ("-o", None): in a short cluster the first value option ends the cluster.
    """
    if arg.startswith("--"):
        name, eq, value = arg.partition("=")
        return (name, value if eq else None) if _takes_value(name) is True else None
    for i in range(1, len(arg)):
        name = f"-{arg[i]}"
        if _takes_value(name) is True:
            return name, arg[i + 1 :] or None
    return None


def _target(args: Sequence[str], i: int, attached: str | None) -> tuple[str | None, bool, int]:
    """The target of a `-t` just read, whether it was given bare, and the index after it."""
    if attached is not None:
        return attached, False, i
    if i < len(args) and not _is_option_like(args[i]):
        return args[i], False, i + 1
    return None, True, i


def prescan(args: Sequence[str]) -> Scan:
    """Find every FILE and the target in raw arguments, skipping every option's value."""
    files: list[str] = []
    target: str | None = None
    target_given = False
    unknown = False
    typo_values = 0
    after_typo = False
    i = 0
    positional_only = False
    while i < len(args):
        arg = args[i]
        i += 1
        if positional_only or not _is_option_like(arg):
            files.append(arg)
            typo_values += after_typo
        elif arg == "--":
            positional_only = True
        elif (spec := _value_option(arg)) is None:
            typo = _is_unknown(arg)
            unknown = unknown or typo
            after_typo = typo and "=" not in arg
            continue
        elif spec[0] in _TARGET_OPTIONS:
            target, target_given, i = _target(args, i, spec[1])
        elif spec[1] is None:
            i += 1
        after_typo = False
    return Scan(
        files=tuple(files),
        target=target,
        target_given=target_given,
        unknown_option=unknown,
        typo_values=typo_values,
    )


def _split(words: Sequence[str]) -> tuple[list[str], list[str]]:
    """Words Click left to FILE... in a lenient parse: the files, and the options with values."""
    files: list[str] = []
    options: list[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if not _is_option_like(word):
            files.append(word)
            continue
        options.append(word)
        if "=" not in word and i < len(words) and _takes_value(word) is True:
            options.append(words[i])
            i += 1
    return files, options


def _flag_of(arg: str) -> str:
    """The flag an option-like argument names: `--qualty=80` -> `--qualty`, `-vtjpg` -> `-v`."""
    return arg.partition("=")[0] if arg.startswith("--") else arg[:2]


def _flag_names(params: Sequence[click.Parameter]) -> frozenset[str]:
    """Every flag the given parameters define, secondary `--no-x` names included."""
    return frozenset(name for p in params for name in (*p.opts, *p.secondary_opts))


def converter_class(source: str | None, target: str | None) -> type[Converter] | None:
    if source is None or target is None:
        return None
    try:
        return registry.find(source, target)
    except ConvertlyError:
        return None


class ConvertCommand(rich_click.RichCommand):
    """Pre-scans the arguments so the converter's options are known before parsing."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.panels = option_panels()

    @override
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """One plain FILE gets its converter's options; anything else parses leniently.

        An unknown option (a typo) keeps the one-FILE path whatever else was typed: its value
        may look like a FILE, and that path reports the typo with its "did you mean".
        In a lenient parse Click gives FILE... every word it does not know, so they are split
        again: a batch keeps every file, one FILE keeps the first word (as before FILE...).
        Converter options (and anything unknown) are left in `ctx.args`.
        """
        args = join_dimensions(args)
        scan = prescan(args)
        flags = self._flags(args)
        recursive = flags.get("recursive") is True
        literal = flags.get("literal") is True
        # --replace always runs the batch flow, so one file gets the same trash handling.
        in_place = flags.get("in_place") is True
        link = any(is_url(f) for f in scan.files)  # its `?` is no glob, and it is never a batch
        batch = (
            not scan.unknown_option
            and not link
            and (in_place or is_batch(scan.files, recursive=recursive, literal=literal))
        )
        one = None if batch or not scan.files else scan.files[0]
        source = detect_source(one)
        cls = converter_class(source, scan.target)
        ctx.meta[SOURCE_KEY] = source
        ctx.meta[TARGET_KEY] = scan.target
        ctx.meta[FILE_KEY] = scan.files[0] if scan.files else None
        ctx.meta[BATCH_KEY] = batch
        ctx.meta[LINK_KEY] = scan.files if link else None
        # A typo with several files, or with a folder, glob, link or -r: report it before the inputs.
        ctx.meta[TYPO_KEY] = scan.several_beside_typos or (
            scan.unknown_option
            and (
                link or any(is_batch([f], recursive=recursive, literal=literal) for f in scan.files)
            )
        )
        ctx.meta[CONVERTER_KEY] = cls
        if cls is None:
            # Parse leniently: the core reports the unsupported pair, which comes first.
            ctx.ignore_unknown_options = True
            ctx.allow_extra_args = True
        super().parse_args(ctx, args)
        words = [str(w) for w in ctx.params.get("files") or ()]
        files, extra = _split(words) if batch else (words[:1], words[1:])
        ctx.params["files"] = tuple(Path(f) for f in files)
        ctx.args = [*extra, *ctx.args]
        return ctx.args

    def _flags(self, args: Sequence[str]) -> Mapping[str, object]:
        """This command's own options in `args`, found by Click itself (clusters, values)."""
        own: list[click.Parameter] = [p for p in self.params if isinstance(p, click.Option)]
        probe = click.Command(self.name, params=own).make_context(
            self.name,
            list(args),
            resilient_parsing=True,
            ignore_unknown_options=True,
            allow_extra_args=True,
        )
        return probe.params

    @override
    def invoke(self, ctx: click.Context) -> object:
        """Run `convert`; an unexpected error ends through the printer, so `--notify` hears of it.

        Click's own exceptions (usage errors, `Abort`, `Exit`), Ctrl+C and `SystemExit` pass through.
        """
        try:
            return super().invoke(ctx)
        except click.ClickException, click.Abort, click.exceptions.Exit:
            raise
        except Exception as err:
            printer = ctx.meta.get(PRINTER_KEY)
            if not isinstance(printer, Printer):
                raise
            logger.exception("unexpected error")
            printer.fail(Failure(CliCode.ERROR, f"unexpected error: {err}", [], [], None))

    @override
    def get_params(self, ctx: click.Context) -> list[click.Parameter]:
        params = super().get_params(ctx)
        cls = ctx.meta.get(CONVERTER_KEY)
        if cls is None:
            return params
        return [*params, *converter_options(cls)]

    @override
    def format_options(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        write_options(
            self,
            cast("rich_click.RichContext", ctx),
            cast("rich_click.RichHelpFormatter", formatter),
            cls=converter_of(ctx),
            source=ctx.meta.get(SOURCE_KEY),
            target=ctx.meta.get(TARGET_KEY),
            file=ctx.meta.get(FILE_KEY),
        )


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
        printer.fail(
            Failure(ErrorCode.INVALID_INPUT, f"{shown} is a folder, not a file", [], [], None)
        )
    if path.is_file():
        return path
    typo = _typo_before_file(ctx, str(bound), scanned)
    if typo is not None:
        printer.fail(suggest.unknown_option(None, typo, _outer_flags(ctx)))
    return printer.fail(suggest.missing_file(shown))


def _download(
    ctx: click.Context, typed: Sequence[str], printer: Printer, *, in_place: bool
) -> Path:
    """Step 1 for a link: its file, in a temporary folder that goes away with `ctx`.

    `typed` is every FILE word; a link is converted alone.
    """
    if in_place:
        message = "--replace needs a file on this computer, not a link"
        hint = "To replace an existing result, pass --overwrite."
        printer.fail(Failure(CliCode.USAGE, message, [], [], hint))
    if len(typed) > 1:
        message = "a link cannot be combined with other files: convert one link at a time"
        printer.fail(Failure(CliCode.USAGE, message, [], [], None))
    core_settings.temp_dir.mkdir(parents=True, exist_ok=True)
    folder = ctx.with_resource(
        tempfile.TemporaryDirectory(
            prefix="convertly-", dir=core_settings.temp_dir, ignore_cleanup_errors=True
        )
    )
    try:
        with progress(printer.mode) as recorder:
            return fetch(
                typed[0], Path(folder), limit=core_settings.max_input_size, progress=recorder
            )
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=None))


def _named(files: tuple[Path, ...], link: Sequence[str] | None) -> tuple[Path, ...]:
    """What notices call the inputs: a link by its file name, as `Path` would mangle it."""
    if link is None:
        return files
    return tuple(Path(url_name(f) if is_url(f) else f) for f in link)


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


def no_strays(ctx: click.Context, printer: Printer) -> None:
    """Report a stray word now, before the picker asks a question it would make pointless."""
    if (stray := _stray_argument(ctx.args)) is not None:
        hint = f"Try '{ctx.command_path} --help' for help."
        printer.fail(
            Failure(CliCode.USAGE, f"Got unexpected extra argument ({stray})", [], [], hint)
        )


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
        validate_conversion(source, target, options, check_requirements=False)
    except ConvertlyError as err:
        rank = 0 if all(cls.applies(name, target) for name in options) else 1
        return rank, suggest.failure_from(err, file_name=file_name, typed=target, source=source)
    return None


def _fitting_targets(
    args: Sequence[str], file_name: str, source: str, printer: Printer, *, can_install: bool
) -> list[str]:
    """Step 2a, with no target: the targets the typed options fit, checked before any question.

    When they fit none, the most telling failure is reported at once, so a bad `--resize` never
    waits behind the picker. With `can_install`, targets that need a download count as well.
    """
    find_targets = suggest.pickable_targets if can_install else suggest.available_targets
    targets = find_targets(source)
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


def converter_for(  # noqa: PLR0913 - everything after `printer` is keyword-only
    path: Path,
    target: str | None,
    printer: Printer,
    *,
    can_prompt: bool,
    args: Sequence[str],
    can_install: bool = False,
) -> tuple[str, type[Converter]]:
    """Step 2: a target must be given (or picked), and it must name a registered pair.

    `can_install`: the caller goes on to `offer.ensure`, so the picker may offer targets that
    need a download.
    """
    source = _source(path, printer)
    if target is None or target == TARGET_MISSING:
        fitting = _fitting_targets(args, path.name, source, printer, can_install=can_install)
        if not can_prompt or not fitting:
            printer.fail(suggest.missing_target(path.name, source))
        target = prompts.pick_target(path.name, source, fitting)
    try:
        cls = registry.find(source, target)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name, typed=target, source=source))
    return target, cls


def typed_options(ctx: click.Context, cls: type[Converter], printer: Printer) -> dict[str, object]:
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
    "convertly photo.png -t jpg --dry-run\n\n"
    "convertly https://example.com/photo.png -t jpg"
)


@click.command(cls=ConvertCommand, epilog=EXAMPLES)
@click.argument("files", metavar="FILE...", nargs=-1, required=True, type=click.Path())
@click.option(
    "-t",
    "--to",
    "target",
    is_flag=False,
    flag_value=TARGET_MISSING,
    default=None,
    shell_complete=values.targets,
    help="Target format, e.g. jpg.",
)
@click.option("-o", "--output-dir", type=click.Path(path_type=Path), help="Where to write.")
@click.option("--overwrite", is_flag=True, help="Replace an existing output file.")
@click.option("--skip-existing", is_flag=True, help="Leave a file alone when its output exists.")
@click.option(
    "--update", is_flag=True, help="Convert a file only when it is newer than its output."
)
@click.option(
    "-r", "--recursive", is_flag=True, help="Convert the files in folders, and in their folders."
)
@click.option(
    "-j",
    "--jobs",
    type=click.IntRange(min=1),
    default=None,
    help="How many files to convert at once. Default: one per CPU.",
)
@click.option(
    "--name",
    "name_template",
    metavar="TEMPLATE",
    help="Output file name, or a template in quotes, e.g. '{stem}-small'; also {ext}, {source_ext} and {n}. No dot: .{ext} is added.",
)
@click.option("--fail-fast", is_flag=True, help="Stop starting files after the first failure.")
@click.option(
    "--replace",
    "in_place",
    is_flag=True,
    help="Convert in place; each original goes to the trash, never deleted.",
)
@click.option("--dry-run", is_flag=True, help="Show what would be written, without writing it.")
@click.option(
    "--keep-times", is_flag=True, help="Give the result the source's access and modification times."
)
@click.option("--open", "open_", is_flag=True, help="Open the result when the conversion is done.")
@click.option("--reveal", is_flag=True, help="Show the result in the file manager when done.")
@click.option(
    "--notify", is_flag=True, help="Show desktop notifications when the conversion starts and ends."
)
# For the right-click menu, whose files are names: one that is gone must not match others.
@click.option("--literal", is_flag=True, hidden=True, help="Never read a FILE as a glob.")
# For the right-click menu: Explorer's Ctrl+Z removes the files the click created.
@click.option(
    "--undoable", is_flag=True, hidden=True, help="Let Explorer undo the new files (Windows)."
)
@output_options
@click.pass_context
def convert(  # noqa: PLR0913 - one parameter per flag
    ctx: click.Context,
    *,
    files: tuple[Path, ...],
    target: str | None,
    output_dir: Path | None,
    overwrite: bool,
    skip_existing: bool,
    update: bool,
    recursive: bool,
    literal: bool,
    undoable: bool,
    jobs: int | None,
    name_template: str | None,
    fail_fast: bool,
    in_place: bool,
    dry_run: bool,
    keep_times: bool,
    open_: bool,
    reveal: bool,
    notify: bool,
    quiet: bool,
    verbose: bool,
    json: bool,
    log_file: Path | None,
    no_color: bool,
    **_converter_values: object,  # generated options; the user's ones come from `user_set`
) -> None:
    """Convert FILE to another format; several files, globs or folders (-r) make a batch.

    FILE may be a link (http or https); its result goes to the current folder.
    Add FILE and -t to --help to see the options of that conversion.
    Encrypted PDFs prompt for a password in an interactive terminal.
    """
    mode = choose_mode(
        json=json,
        quiet=quiet,
        no_color=no_color,
        isatty=sys.stdout.isatty(),
        env=os.environ,
    )
    link = cast("tuple[str, ...] | None", ctx.meta.get(LINK_KEY))
    # A dry run never notifies, not even a failure. The notices of one run share a tag.
    tag = notifier.new_tag() if notify and not dry_run else None
    printer = Printer(mode, _failure_notifier(_named(files, link), output_dir, tag=tag))
    ctx.meta[PRINTER_KEY] = printer
    try:
        configure_logging(verbose=verbose, log_file=log_file)
    except OSError as err:
        printer.fail(
            Failure(
                ErrorCode.INVALID_INPUT,
                f"cannot open log file {log_file}: {err.strerror}",
                [],
                [],
                None,
            )
        )
    existing = _existing_policy(
        printer, overwrite=overwrite, skip_existing=skip_existing, update=update
    )
    if in_place and (output_dir is not None or name_template is not None):
        message = "--replace converts in place, so it cannot be combined with -o or --name"
        printer.fail(Failure(CliCode.USAGE, message, [], [], None))
    if link is not None and output_dir is None:
        output_dir = Path()  # a link has no folder of its own
    # --json keeps stdout for the JSON object alone, so it never prompts.
    can_prompt = prompts.is_interactive() and not json
    if ctx.meta.get(BATCH_KEY):
        from convertly_cli.convert.batch import BatchRequest, run_batch_command

        request = BatchRequest(
            files=files,
            target=target,
            output_dir=output_dir,
            existing=existing,
            recursive=recursive,
            literal=literal,
            jobs=jobs,
            name=name_template,
            fail_fast=fail_fast,
            in_place=in_place,
            dry_run=dry_run,
            keep_times=keep_times,
            open_=open_,
            reveal=reveal,
            notify_tag=tag,
            undoable=undoable and existing == "fail" and not in_place,
            verbose=verbose,
            log_file=log_file,
            can_prompt=can_prompt,
        )
        run_batch_command(ctx, printer, request)
    if ctx.meta.get(TYPO_KEY):
        _report_typo(ctx, files, printer)
    path = (
        _input(ctx, files[0], printer)
        if link is None
        else _download(ctx, link, printer, in_place=in_place)
    )
    no_strays(ctx, printer)
    can_install = offer.allowed(printer, can_prompt=can_prompt) and not dry_run
    target, cls = converter_for(
        path, target, printer, can_prompt=can_prompt, args=ctx.args, can_install=can_install
    )
    options = typed_options(ctx, cls, printer)
    file_name = render_file_name(name_template, path, target, printer)
    overwrite_output = _replace_output(
        path,
        target,
        options,
        printer,
        existing=existing,
        out_dir=output_dir,
        name=file_name,
        notify_tag=tag,
    )
    if dry_run:
        try:
            plan = plan_conversion(
                path,
                target,
                options,
                out_dir=output_dir,
                overwrite=overwrite_output,
                name=file_name,
            )
        except ConvertlyError as err:
            printer.fail(suggest.failure_from(err, file_name=path.name, typed=target))
        printer.plan(plan)
        return
    offer.ensure([cls], printer, can_prompt=can_prompt)
    _notify_starting(path, target, output_dir or path.parent, tag=tag)
    logger.debug("converting %s to %s with %s", path, target, cls.__name__)
    outcome = convert_one(
        path,
        target,
        options,
        printer,
        out_dir=output_dir,
        overwrite=overwrite_output,
        name=file_name,
        can_prompt=can_prompt,
    )
    result = outcome.result
    if keep_times:
        runner.keep_times(path, result.output)
    result, kept = _placed(result) if undoable and existing == "fail" else (result, [])
    printer.success(replace(outcome, result=result), verbose=verbose)
    _notify_converted(result, kept, tag=tag)
    if open_ or reveal:
        click.launch(str(result.output), locate=reveal)


def convert_one(  # noqa: PLR0913 - one keyword per conversion setting
    path: Path,
    target: str,
    options: dict[str, object],
    printer: Printer,
    *,
    out_dir: Path | None,
    overwrite: bool,
    name: str | None,
    can_prompt: bool,
) -> Outcome:
    input_size = path.stat().st_size
    while True:
        started = time.perf_counter()
        try:
            with progress(printer.mode) as recorder:
                result = core_convert(
                    path,
                    target,
                    options=options,
                    out_dir=out_dir,
                    overwrite=overwrite,
                    options_are_strings=False,
                    progress=recorder,
                    name=name,
                )
        except ConvertlyError as err:
            if can_prompt and isinstance(err, PasswordRequired):
                options = options.copy()
                options["password"] = prompts.pdf_password(path)
                can_prompt = False
                continue
            printer.fail(suggest.failure_from(err, file_name=path.name, typed=target))
        break
    seconds = time.perf_counter() - started
    logger.debug("converted %s in %.3f s, stages %s", path, seconds, recorder.stages)
    return Outcome(
        result=result,
        src=path,
        input_size=input_size,
        output_size=result.output.stat().st_size,
        seconds=seconds,
        stages=recorder.stages,
    )


def _placed(result: ConversionResult) -> tuple[ConversionResult, list[tuple[Path, Path]]]:
    """Put the output in place for Explorer's undo; the result where it is now, and if kept aside."""
    where = undo.place_undoable([result.output])
    return result.model_copy(update={"output": where[result.output]}), undo.kept_aside(where)


def _notify_starting(path: Path, target: str, folder: Path, *, tag: str | None) -> None:
    """Under `--notify`, say that `path` is being converted; the end notice will replace it."""
    if tag is not None:
        notifier.start(replace(notices.starting([path], target, [folder]), tag=tag))


def _notify_converted(
    result: ConversionResult, kept: Sequence[tuple[Path, Path]], *, tag: str | None
) -> None:
    if tag is not None:
        notice = notices.converted(result.output, result.target_format)
        notifier.show(replace(notices.with_kept(notice, kept), tag=tag))


def _failure_notifier(
    files: Sequence[Path], output_dir: Path | None, *, tag: str | None
) -> Callable[[Failure], None] | None:
    """What `Printer.fail` calls under `--notify` (a `tag`): one notice naming the file, or the count."""
    if tag is None:
        return None
    name = files[0].name if len(files) == 1 else f"{len(files)} files"

    def notify_failure(failure: Failure) -> None:
        named = [*files, *map(Path, failure.suggestions)]
        folders = [path.parent for path in named]
        if output_dir is not None:
            folders.append(output_dir)
        notifier.show(replace(notices.failed(name, failure.message, folders), tag=tag))

    return notify_failure


def _existing_policy(
    printer: Printer, *, overwrite: bool, skip_existing: bool, update: bool
) -> ExistingPolicy:
    """What to do with an output that exists; `--overwrite`, `--skip-existing`, `--update` exclude."""
    if overwrite + skip_existing + update > 1:
        message = "--overwrite, --skip-existing and --update cannot be combined"
        printer.fail(Failure(CliCode.USAGE, message, [], [], None))
    if overwrite:
        return "overwrite"
    if skip_existing:
        return "skip"
    return "update" if update else "fail"


def _report_typo(ctx: click.Context, files: Sequence[Path], printer: Printer) -> None:
    """An unknown option in what would be a batch: report it with "did you mean" first.

    Whether its value or the next word is a file cannot be told, so the words are not checked
    as files before the typo is: a stray file would only hide the real mistake.
    """
    for word in [*map(str, files), *ctx.args]:
        if _is_option_like(word) and _is_unknown(word):
            printer.fail(suggest.unknown_option(None, _flag_of(word), _outer_flags(ctx)))


def render_file_name(template: str | None, path: Path, target: str, printer: Printer) -> str | None:
    """`--name` for one file: the template filled in, or None for the default name."""
    if template is None:
        return None
    try:
        check_name_template(template)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name, typed=target))
    return render_name(template, src=path, target_ext=target, n=1)


def _replace_output(  # noqa: PLR0913 - one keyword per conversion setting
    path: Path,
    target: str,
    options: dict[str, object],
    printer: Printer,
    *,
    existing: ExistingPolicy,
    out_dir: Path | None,
    name: str | None,
    notify_tag: str | None,
) -> bool:
    """Whether to replace the output of one file; a skip is reported (and notified) and exits 0."""
    if existing in ("fail", "overwrite"):
        return existing == "overwrite"
    try:
        plan = plan_conversion(path, target, options, out_dir=out_dir, overwrite=True, name=name)
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=path.name, typed=target))
    output = plan.output
    if not output.exists():
        return False
    if existing == "update" and output.stat().st_mtime < path.stat().st_mtime:
        return True
    reason, said = (
        (SkipCode.EXISTS, "exists")
        if existing == "skip"
        else (SkipCode.UP_TO_DATE, "is up to date")
    )
    _print_skip(printer.mode, plan, reason, f"skipped {path.name}: {output.name} {said}")
    if notify_tag is not None:
        notifier.show(replace(notices.skipped(path.name, f"{output.name} {said}"), tag=notify_tag))
    sys.exit(0)


def _print_skip(mode: Mode, plan: ConversionPlan, reason: str, line: str) -> None:
    """One skipped file: its line, or today's result object with `skipped` and `reason`."""
    match mode:
        case Mode.QUIET:
            return
        case Mode.JSON:
            result = ConversionResult(
                output=plan.output,
                source_format=plan.source_format,
                target_format=plan.target_format,
                converter=plan.converter,
            )
            body = {**result.model_dump(mode="json"), "skipped": True, "reason": reason}
            click.echo(json_module.dumps(body))
        case _:
            safe_echo(line)
