"""Output modes: how the CLI prints a result, a plan, an error and progress.

Every mode is decided once by `choose_mode`. JSON prints machine-readable objects on stdout;
RICH uses colour and a live progress display on stderr; PLAIN is the same text without
colour or escapes; QUIET prints nothing but still signals failure through the exit status.
"""

import json
import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, override

import click
from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.text import Text

from convertly_cli.common.exit_codes import exit_status
from convertly_core.framework.options import kebab
from convertly_core.sizes import human_size, percent_text

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence

    from convertly_core.engine.conversion import ConversionPlan
    from convertly_core.errors import ErrorDetail
    from convertly_core.framework.models import ConversionResult
    from convertly_core.framework.progress import Progress


_LOGGERS = ("convertly_cli", "convertly_core")
_STDERR_FORMAT = "%(levelname)s %(name)s: %(message)s"
_FILE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class _StderrHandler(logging.Handler):
    """Writes each record to stderr; click.echo resolves sys.stderr at call time."""

    @override
    def emit(self, record: logging.LogRecord) -> None:
        click.echo(self.format(record), err=True)


class _WithoutException(logging.Filter):
    """Keeps logged exceptions off the terminal: the printer already reports them in one line."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        return record.exc_info is None


_installed: list[logging.Handler] = []


def close_logging() -> None:
    """Remove and close the handlers `configure_logging` added, and reset the logger levels."""
    root = logging.getLogger()
    for handler in _installed:
        root.removeHandler(handler)
        handler.close()
    _installed.clear()
    for name in _LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)


def configure_logging(*, verbose: bool, log_file: Path | None) -> None:
    """Route CLI and core log records to stderr and `log_file`.

    With `verbose`, DEBUG and logged tracebacks go to stderr; with `log_file`, DEBUG (tracebacks
    included) is appended to it as UTF-8. Otherwise only WARNING goes to stderr, and logged
    exceptions stay off it. Handlers from an earlier call are removed first, so repeated calls
    in one process do not pile up. Call `close_logging` when the command is done.
    """
    close_logging()
    root = logging.getLogger()

    stderr = _StderrHandler()
    stderr.setFormatter(logging.Formatter(_STDERR_FORMAT))
    if verbose:
        stderr.setLevel(logging.DEBUG)
    else:
        stderr.setLevel(logging.WARNING)
        stderr.addFilter(_WithoutException())
    _installed.append(stderr)

    if log_file is not None:
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter(_FILE_FORMAT))
        _installed.append(file_handler)

    for handler in _installed:
        root.addHandler(handler)
    debug = verbose or log_file is not None
    for name in _LOGGERS:
        logging.getLogger(name).setLevel(logging.DEBUG if debug else logging.NOTSET)


class Mode(StrEnum):
    """How output is rendered."""

    RICH = "rich"
    PLAIN = "plain"
    JSON = "json"
    QUIET = "quiet"


def output_options(f: Callable[..., object]) -> Callable[..., object]:
    """The output flags every command that prints a result takes (spec 5.6)."""
    f = click.option("--no-color", is_flag=True, help="Print without colour or escapes.")(f)
    f = click.option("--log-file", type=click.Path(path_type=Path), help="Append a log to PATH.")(f)
    f = click.option("--json", is_flag=True, help="Print the result as JSON on stdout.")(f)
    f = click.option("-v", "--verbose", is_flag=True, help="Show how long each stage took.")(f)
    return click.option("-q", "--quiet", is_flag=True, help="Print nothing on success.")(f)


def choose_mode(
    *,
    json: bool,
    quiet: bool,
    no_color: bool,
    isatty: bool,
    env: Mapping[str, str],
) -> Mode:
    """Pick the output mode. `json` wins over `quiet`; colour needs a TTY that allows it."""
    if json:
        return Mode.JSON
    if quiet:
        return Mode.QUIET
    if not isatty or no_color or env.get("NO_COLOR", ""):
        return Mode.PLAIN
    return Mode.RICH


@dataclass(frozen=True, slots=True)
class Outcome:
    """What a finished conversion reports back to the printer."""

    result: ConversionResult
    src: Path
    input_size: int
    output_size: int
    seconds: float
    stages: dict[str, float]


def _change(input_size: int, output_size: int) -> str:
    """The size change in brackets, e.g. ` (-72%)`; empty when there is no input size."""
    if input_size == 0:
        return ""
    return f" ({percent_text((output_size - input_size) / input_size * 100)})"


def result_line(o: Outcome, mode: Mode) -> str:
    """One line describing a finished conversion, in RICH or PLAIN style."""
    rich = mode is Mode.RICH
    arrow = "→" if rich else "->"
    prefix = "✓ " if rich else ""
    line = (
        f"{prefix}{o.src.name} {arrow} {o.result.output.name}  "
        f"{human_size(o.input_size)} {arrow} {human_size(o.output_size)}"
        f"{_change(o.input_size, o.output_size)}  {o.seconds:.1f} s"
    )
    if o.result.files:
        count = len(o.result.files)
        line += f", {count} file{'' if count == 1 else 's'} zipped"
    if (report := o.result.report) is not None:
        line += f", {report.describe()}"
    return line


@dataclass(frozen=True, slots=True)
class Failure:
    """An error to render: its stable code, message, field errors, suggestions and a hint.

    The message carries any "did you mean" or "can become" text for people; `suggestions`
    is the same choice as a list, for JSON. The hint is one or more plain lines of help.
    """

    code: str
    message: str
    errors: list[ErrorDetail]
    suggestions: list[str]
    hint: str | None


def error_body(f: Failure) -> dict[str, object]:
    """A failure as the JSON object every command prints."""
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in f.errors]
    return {
        "error": {
            "code": f.code,
            "message": f.message,
            "errors": errors,
            "suggestions": f.suggestions,
        }
    }


def _field_errors(f: Failure) -> list[ErrorDetail]:
    """The field errors worth a line of text: one that only repeats the message is left out."""
    return [e for e in f.errors if e["msg"] != f.message]


def _option_label(loc: tuple[int | str, ...]) -> str:
    """The flag a field error is about: its first location part as `--flag`; empty if none."""
    return f"--{kebab(str(loc[0]))}" if loc else ""


def _field_line(e: ErrorDetail) -> str:
    label = _option_label(e["loc"])
    return f"  {label}: {e['msg']}" if label else f"  {e['msg']}"


def _plan_options(options: Mapping[str, object]) -> str:
    if not options:
        return "(none)"
    return ", ".join(f"{k}={option_value(v)}" for k, v in options.items())


def option_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def safe_echo(text: str, *, err: bool = False) -> None:
    """Echo `text`; characters the stream cannot encode become `?` instead of raising."""
    stream = sys.stderr if err else sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    click.echo(text.encode(encoding, "replace").decode(encoding), err=err)


class ProgressRecorder:
    """Callable progress sink that also keeps how many seconds each stage took."""

    def __init__(
        self,
        display: _Display | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.stages: dict[str, float] = {}
        self._display = display
        self._clock = clock
        self._stage: str | None = None
        self._since = 0.0

    def __call__(self, p: Progress) -> None:
        now = self._clock()
        if p.stage != self._stage:
            self._close_stage(now)
            self._stage = p.stage
            self._since = now
        if self._display is not None:
            self._display.update(p)

    def finish(self) -> None:
        """Close the running stage; call once, when the conversion is over."""
        self._close_stage(self._clock())
        self._stage = None

    def _close_stage(self, now: float) -> None:
        if self._stage is not None:
            self.stages[self._stage] = self.stages.get(self._stage, 0.0) + now - self._since


class _Display:
    """A transient live display: a spinner, switched to a bar once a fraction is known.

    It appears only after `delay` seconds, so fast conversions never flicker.
    """

    def __init__(self, console: Console, delay: float = 0.3) -> None:
        self._console = console
        self._lock = threading.Lock()
        self._timer = threading.Timer(delay, self._show)
        self._live: Live | None = None
        self._last: Progress | None = None
        self._closed = False

    def start(self) -> None:
        self._timer.start()

    def update(self, p: Progress) -> None:
        with self._lock:
            self._last = p
            if self._live is not None:
                self._live.update(_render(p), refresh=True)

    def close(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._closed = True
            if self._live is not None:
                self._live.stop()

    def _show(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._live = Live(
                _render(self._last),
                console=self._console,
                transient=True,
                refresh_per_second=10,
            )
            self._live.start()


def _render(p: Progress | None) -> RenderableType:
    if p is None or not 0.0 < p.fraction < 1.0:
        return Spinner("dots", text=p.stage if p else "working")
    return Group(Text(p.stage), ProgressBar(total=1.0, completed=p.fraction, width=40))


@contextmanager
def progress(mode: Mode) -> Generator[ProgressRecorder]:
    """Yield a progress callable for a conversion; RICH mode also shows it on stderr."""
    if mode is not Mode.RICH:
        recorder = ProgressRecorder()
        try:
            yield recorder
        finally:
            recorder.finish()
        return
    display = _Display(Console(stderr=True))
    recorder = ProgressRecorder(display)
    display.start()
    try:
        yield recorder
    finally:
        display.close()
        recorder.finish()


class Printer:
    """Writes everything the CLI says, in one mode.

    `on_failure`, if given, is called with each failure `fail` reports, just before it exits:
    `--notify` uses it so every way a command can end tells the user.
    """

    def __init__(self, mode: Mode, on_failure: Callable[[Failure], None] | None = None) -> None:
        self.mode = mode
        self._on_failure = on_failure

    def success(self, o: Outcome, *, verbose: bool) -> None:
        """Report a finished conversion on stdout (JSON object) or as one result line."""
        match self.mode:
            case Mode.QUIET:
                return
            case Mode.JSON:
                click.echo(json.dumps(o.result.model_dump(mode="json")))
            case _:
                click.echo(result_line(o, self.mode))
                if verbose:
                    self._stage_lines(o.stages)

    def plan(self, p: ConversionPlan) -> None:
        """Show what a conversion would do, without doing it."""
        match self.mode:
            case Mode.QUIET:
                return
            case Mode.JSON:
                body: dict[str, Any] = {
                    "source_format": p.source_format,
                    "target_format": p.target_format,
                    "converter": p.converter,
                    "options": p.options,
                    "output": str(p.output),
                }
                click.echo(json.dumps(body))
            case _:
                click.echo(f"converter: {p.converter}")
                click.echo(f"options: {_plan_options(p.options)}")
                click.echo(f"output: {p.output}")

    def fail(self, f: Failure) -> NoReturn:
        """Render an error, then exit with the status for its code."""
        self._render_failure(f)
        if self._on_failure is not None:
            self._on_failure(f)
        sys.exit(exit_status(f.code))

    def _render_failure(self, f: Failure) -> None:
        match self.mode:
            case Mode.JSON:
                click.echo(json.dumps(error_body(f)))
            case Mode.RICH:
                self._rich_failure(f)
            case Mode.PLAIN:
                self._plain_failure(f)
            case Mode.QUIET:
                self._plain_failure(f)  # quiet silences results, never errors (spec 5.6)

    def note(self, text: str) -> None:
        """A side remark on stderr; silent in JSON and QUIET modes."""
        if self.mode in (Mode.JSON, Mode.QUIET):
            return
        click.echo(text, err=True)

    def _stage_lines(self, stages: Mapping[str, float]) -> None:
        for stage, seconds in stages.items():
            self.note(f"  {stage} {seconds:.1f} s")

    def _plain_failure(self, f: Failure) -> None:
        click.echo(f"Error: {f.message}", err=True)
        for e in _field_errors(f):
            click.echo(_field_line(e), err=True)
        if f.hint is not None:
            click.echo(f.hint, err=True)

    def _rich_failure(self, f: Failure) -> None:
        console = Console(stderr=True)
        console.print(Text.assemble(("Error: ", "bold red"), f.message))
        for e in _field_errors(f):
            console.print(Text(_field_line(e), style="dim"))
        if f.hint is not None:
            console.print(Text(f.hint, style="dim"))


def printer_for(*, as_json: bool) -> Printer:
    """A printer in the mode the flags and the terminal ask for."""
    mode = choose_mode(
        json=as_json, quiet=False, no_color=False, isatty=sys.stdout.isatty(), env=os.environ
    )
    return Printer(mode)


def show(
    renderables: Sequence[RenderableType | str], mode: Mode, *, soft_wrap: bool = False
) -> None:
    """Print to stdout; colour only in RICH mode, nothing interpreted as markup.

    `soft_wrap` leaves long lines whole for the terminal to wrap, which keeps a path copyable.
    """
    plain = mode is not Mode.RICH
    console = Console(
        no_color=plain, markup=False, highlight=False, emoji=False, soft_wrap=soft_wrap
    )
    for item in renderables:
        console.print(Text(item) if isinstance(item, str) else item)
