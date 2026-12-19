"""Batch output: listeners that show a running batch and its summary, one per output mode.

A listener is fed `BatchEvent`s by the runner (from one thread) and then closed with the
user's command line, so it can print the summary and the next-step hint (spec 5.7).
"""

import json
import shlex
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, override

import click
from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.progress import (
    BarColumn,
    Progress,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.text import Text

from convertly_cli.common.output import Mode, human_size, option_value, safe_echo
from convertly_core.engine import (
    BatchEvent,
    BatchFinished,
    BatchPlan,
    ItemFinished,
    ItemProgress,
    ItemStarted,
    Skipped,
    Tally,
)
from convertly_core.framework.options import kebab
from convertly_core.sizes import percent_text

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence
    from pathlib import Path

    from convertly_core.engine import BatchItem

LINES_UP_TO = 200
"""Converted files get a line of their own only in batches up to this many items (or with -v)."""

_ROW_NAME_WIDTH = 24
_ROW_BAR_WIDTH = 14
_BAR_DELAY = 0.3
_ELLIPSIS = "…"
_ASCII_ELLIPSIS = "..."
_UNBOUNDED = 10**9
_FALLBACK_COMMAND = "the same command with --skip-existing"


def _no_op() -> None:
    return


def shared_root(paths: Sequence[Path]) -> Path | None:
    """The folder every path is in, or None when they share none (or there are no paths)."""
    if not paths:
        return None
    common = paths[0].parent
    for path in paths[1:]:
        while common not in (path.parent, *path.parent.parents):
            if common == common.parent:
                return None
            common = common.parent
    return common if common.parts else None


def shorten(path: Path, root: Path | None, width: int, *, ascii_only: bool = False) -> str:
    """`path` without `root`, as a posix string cut in the middle to fit `width`."""
    try:
        text = (path.relative_to(root) if root is not None else path).as_posix()
    except ValueError:
        text = path.as_posix()
    if len(text) <= width:
        return text
    ellipsis = _ASCII_ELLIPSIS if ascii_only else _ELLIPSIS
    keep = max(width - len(ellipsis), 2)
    tail = keep // 2
    return f"{text[: keep - tail]}{ellipsis}{text[-tail:]}"


class BatchOutput(Protocol):
    """What the runner talks to: events while the batch runs, then `close`."""

    def __call__(self, event: BatchEvent) -> None: ...

    def close(self, command: Sequence[str]) -> None:
        """Print the summary and the next-step hint; call once, after the last event."""
        ...


def _percent(input_size: int | None, output_size: int | None) -> int | None:
    if input_size is None or input_size == 0 or output_size is None:
        return None
    return round((output_size - input_size) / input_size * 100)


def _percent_text(pct: int | None) -> str:
    return "" if pct is None else percent_text(pct)


def _report_text(event: ItemFinished) -> str:
    """`, lossy, quality 78, SSIM 0.973` for an item whose converter reported; else empty."""
    return f", {event.report.describe()}" if event.report is not None else ""


def _command_text(command: Sequence[str], width: int) -> str:
    """The rerun command: the user's, made to leave finished outputs alone.

    `--update` already does, so it stays as it is; `--overwrite` cannot go with
    `--skip-existing`, so it is swapped for it.
    """
    argv = list(command)
    fallback = _FALLBACK_COMMAND
    if "--update" in argv:
        fallback = "the same command"
    elif "--skip-existing" not in argv:
        if "--overwrite" in argv:
            argv = [word for word in argv if word != "--overwrite"]
            fallback = f"{_FALLBACK_COMMAND} instead of --overwrite"
        argv.append("--skip-existing")
    text = subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)
    return text if len(text) <= width else fallback


@dataclass(frozen=True, slots=True)
class _Problem:
    status: str
    path: Path
    message: str


class _Listener:
    """Counts a batch's events and knows how to word its summary; modes decide how to show it."""

    def __init__(self, plan: BatchPlan, *, verbose: bool) -> None:
        self.plan = plan
        self.root = shared_root([item.src for item in plan.items])
        self._show_converted = verbose or len(plan.items) <= LINES_UP_TO
        self._started = time.perf_counter()
        self._tally = Tally()
        self._finished: BatchFinished | None = None
        self._done = 0
        self._in_bytes = 0
        self._out_bytes = 0
        self._trashed = 0
        self.problems: list[_Problem] = []
        self.results: dict[int, ItemFinished] = {}

    def __call__(self, event: BatchEvent) -> None:
        self._tally.add(event)
        match event:
            case ItemStarted():
                self.on_started(event)
            case ItemProgress():
                self.on_progress(event)
            case ItemFinished():
                self._record(event)
                self.on_item(event)
            case BatchFinished():
                self._finished = event

    def on_started(self, event: ItemStarted) -> None: ...

    def on_progress(self, event: ItemProgress) -> None: ...

    def on_item(self, event: ItemFinished) -> None: ...

    def _record(self, event: ItemFinished) -> None:
        self.results[event.index] = event
        if event.status != "not_started":
            self._done += 1
        if event.status == "converted":
            self._in_bytes += event.input_size or 0
            self._out_bytes += event.output_size or 0
            self._trashed += event.trashed
        elif event.status in ("skipped", "failed"):
            src = self.plan.items[event.index].src
            self.problems.append(_Problem(event.status, src, event.message or event.code or ""))

    @property
    def summary(self) -> BatchFinished:
        return self._finished or self._tally.finished(interrupted=True)

    def should_show(self, event: ItemFinished) -> bool:
        """Whether a finished item gets a line of its own while the batch runs."""
        if event.status in ("skipped", "failed"):
            return True
        if event.status != "converted":
            return False
        return self._show_converted or self.plan.items[event.index].renamed_from is not None

    def name(self, path: Path, *, ascii_only: bool, width: int = _UNBOUNDED) -> str:
        return shorten(path, self.root, width, ascii_only=ascii_only)

    def summary_text(self, *, ascii_only: bool) -> str:
        done = self.summary
        arrow, dot = ("->", "-") if ascii_only else ("→", "·")
        seconds = time.perf_counter() - self._started
        text = (
            f"{done.converted} converted, {done.skipped} skipped, {done.failed} failed"
            f" in {seconds:.1f} s"
        )
        if done.converted:
            pct = _percent(self._in_bytes, self._out_bytes)
            change = f" ({pct:+d}%)" if pct is not None else ""
            text += (
                f" {dot} {human_size(self._in_bytes)} {arrow} {human_size(self._out_bytes)}{change}"
            )
        if done.not_started:
            text += f", {done.not_started} not started"
        if self._trashed:
            originals = "original" if self._trashed == 1 else "originals"
            text += f" {dot} {self._trashed} {originals} moved to trash"
        return text

    def problem_lines(self, *, ascii_only: bool) -> list[tuple[str, str]]:
        """`(status, line)` for each skipped or failed item, in the order they finished."""
        return [
            (p.status, f"  {p.status:<8} {self.name(p.path, ascii_only=ascii_only)}  {p.message}")
            for p in self.problems
        ]

    def note_lines(self, *, ascii_only: bool) -> list[str]:
        """Dropped-option lines, then one line per renamed output."""
        arrow = "->" if ascii_only else "→"
        dropped: dict[str, list[str]] = {}
        renamed: list[str] = []
        for index, item in enumerate(self.plan.items):
            result = self.results.get(index)
            if result is None or result.status != "converted":
                continue
            for option in item.dropped:
                dropped.setdefault(option, []).append(self.name(item.src, ascii_only=ascii_only))
            if item.renamed_from is not None and item.output is not None:
                src = self.name(item.src, ascii_only=ascii_only)
                renamed.append(
                    f"  {src} {arrow} {item.output.name} (renamed: {item.renamed_from.name} is taken)"
                )
        lines = [f"  --{kebab(o)} not used for: {', '.join(p)}" for o, p in dropped.items()]
        return lines + renamed

    def hint(self, command: Sequence[str], width: int) -> str | None:
        done = self.summary
        reencoded = self._reencoded_in_place()
        if reencoded and (done.interrupted or done.not_started or done.failed):
            # --skip-existing cannot skip a file whose output is the file itself.
            files = "file" if reencoded == 1 else "files"
            stopped = f"Stopped at {self._done}/{len(self.plan.items)}"
            lead = f"{done.failed} failed" if done.failed and not done.not_started else stopped
            return (
                f"{lead}. A rerun would re-encode the {reencoded} {files} already done again; "
                "convert only the files not converted."
            )
        if done.interrupted or done.not_started:
            return (
                f"Stopped at {self._done}/{len(self.plan.items)}. Rerun to continue: "
                f"{_command_text(command, width)}"
            )
        if done.failed:
            return (
                f"{done.failed} failed. Fix it, then convert only what is missing: "
                f"{_command_text(command, width)}"
            )
        return None

    def _reencoded_in_place(self) -> int:
        """How many files were converted in place into their own format (`--replace`)."""
        items = self.plan.items
        return sum(
            1
            for index, result in self.results.items()
            if result.status == "converted"
            and items[index].in_place
            and items[index].output == items[index].src
        )

    def close(self, command: Sequence[str]) -> None:
        raise NotImplementedError


class PlainOutput(_Listener):
    """One ASCII line per finished item on stdout, then the summary; never colour."""

    @override
    def on_item(self, event: ItemFinished) -> None:
        if not self.should_show(event):
            return
        item = self.plan.items[event.index]
        path = self.name(item.src, ascii_only=True)
        if event.status == "converted" and event.output is not None:
            change = _percent_text(_percent(event.input_size, event.output_size))
            line = f"converted {path} -> {event.output.name}  {change}".rstrip()
            safe_echo(line + _report_text(event))
        else:
            safe_echo(f"{event.status} {path}  {event.message or event.code or ''}")

    @override
    def close(self, command: Sequence[str]) -> None:
        safe_echo(self.summary_text(ascii_only=True))
        for _, line in self.problem_lines(ascii_only=True):
            safe_echo(line)
        for line in self.note_lines(ascii_only=True):
            safe_echo(line)
        width = shutil.get_terminal_size().columns
        if (hint := self.hint(command, width)) is not None:
            safe_echo(hint)


class QuietOutput(_Listener):
    """Nothing on success; the skipped and failed lines on stderr when anything failed."""

    @override
    def close(self, command: Sequence[str]) -> None:
        if not self.summary.failed:
            return
        for _, line in self.problem_lines(ascii_only=True):
            safe_echo(line, err=True)


class JsonOutput(_Listener):
    """One JSON object on stdout when the batch finishes; full paths, ASCII only."""

    @override
    def __call__(self, event: BatchEvent) -> None:
        super().__call__(event)
        if isinstance(event, BatchFinished):
            click.echo(json.dumps(self._body()))

    def _body(self) -> dict[str, object]:
        done = self.summary
        return {
            "target": self.plan.target,
            "items": [self._entry(i, item) for i, item in enumerate(self.plan.items)],
            "summary": {
                "converted": done.converted,
                "skipped": done.skipped,
                "failed": done.failed,
                "not_started": done.not_started,
            },
        }

    def _entry(self, index: int, item: BatchItem) -> dict[str, object]:
        result = self.results.get(index)
        return {
            "source": str(item.src),
            "output": str(result.output) if result and result.output else None,
            "status": result.status if result else "not_started",
            "converter": item.converter,
            "code": result.code if result else None,
            "message": result.message if result else None,
            "dropped": list(item.dropped),
            "renamed_from": str(item.renamed_from) if item.renamed_from else None,
            "input_size": result.input_size
            if result and result.input_size is not None
            else item.input_size,
            "output_size": result.output_size if result else None,
            "seconds": result.seconds if result else None,
            "trashed": result.trashed if result else False,
            "report": result.report.model_dump(mode="json") if result and result.report else None,
        }

    @override
    def close(self, command: Sequence[str]) -> None:
        return


_STATUS_STYLE = {"skipped": "yellow", "failed": "red"}
_STATUS_GLYPH = {"skipped": "↷", "failed": "✗"}


class RichOutput(_Listener):
    """Item lines and two live bars (overall by bytes, one row per running item) on stderr.

    The bars only appear once the batch has run `delay` seconds, so a fast batch never flashes
    them; they are transient. The summary goes to stdout when the batch is over.
    """

    def __init__(  # noqa: PLR0913
        self,
        plan: BatchPlan,
        *,
        verbose: bool,
        console: Console | None = None,
        out: Console | None = None,
        delay: float = _BAR_DELAY,
        timer: Callable[[float, Callable[[], None]], threading.Timer] = threading.Timer,
    ) -> None:
        super().__init__(plan, verbose=verbose)
        self._console = console or Console(stderr=True)
        self._out = out or (console if console is not None else Console())
        self._delay = delay
        self._make_timer = timer
        self._live: Live | None = None
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._rows: dict[int, TaskID] = {}
        self._fractions: dict[int, float] = {}
        self._done_bytes = 0
        self._counts = {"converted": 0, "failed": 0, "skipped": 0}
        self._finished_items = 0
        self._pad = self._name_pad()
        self._overall = Progress(
            TextColumn(f"[bold]Converting to {escape(plan.target)}"),
            BarColumn(bar_width=None),
            TextColumn("{task.fields[n]}/{task.fields[of]}"),
            TextColumn(
                "[green]✓ {task.fields[converted]}  [red]✗ {task.fields[failed]}"
                "  [yellow]↷ {task.fields[skipped]}"
            ),
            TimeRemainingColumn(),
            console=self._console,
        )
        self._row_bars = Progress(
            TextColumn("  {task.description}", style="cyan", markup=False),
            BarColumn(bar_width=_ROW_BAR_WIDTH),
            TextColumn("{task.percentage:>3.0f}%"),
            TextColumn("[dim]{task.fields[stage]:<9}"),
            TimeElapsedColumn(),
            console=self._console,
        )
        self._todo = frozenset(plan.todo)  # `plan.todo` walks every item: read it once
        todo_bytes = sum(plan.items[i].input_size or 0 for i in self._todo)
        self._total_id = self._overall.add_task(
            "all",
            total=max(todo_bytes, 1),
            n=0,
            of=len(plan.items),
            converted=self._counts["converted"],
            failed=self._counts["failed"],
            skipped=self._counts["skipped"],
        )

    def _name_pad(self) -> int:
        limit = max(self._console_width() // 2, _ROW_NAME_WIDTH)
        longest = max((len(self.name(i.src, ascii_only=False)) for i in self.plan.items), default=0)
        return min(longest, limit)

    def _console_width(self) -> int:
        return self._console.width

    def _row_name(self, path: Path) -> str:
        return self.name(path, ascii_only=False, width=_ROW_NAME_WIDTH)

    def _line_name(self, path: Path) -> str:
        return self.name(path, ascii_only=False, width=self._pad or _ROW_NAME_WIDTH)

    def _arm(self) -> None:
        """Show the bars `delay` seconds after the first item starts, whatever events follow."""
        if self._timer is not None:
            return
        if self._delay <= 0:
            self._show()
            self._timer = self._make_timer(0, _no_op)
            return
        self._timer = self._make_timer(self._delay, self._show)
        self._timer.daemon = True
        self._timer.start()

    def _show(self) -> None:
        with self._lock:
            if self._live is not None or self._closed:
                return
            self._live = Live(
                Group(self._overall, self._row_bars),
                console=self._console,
                transient=True,
                refresh_per_second=10,
            )
            self._live.start(refresh=True)

    def _refresh(self) -> None:
        running = sum((self.plan.items[i].input_size or 0) * f for i, f in self._fractions.items())
        self._overall.update(
            self._total_id,
            completed=self._done_bytes + running,
            n=self._finished_items,
            converted=self._counts["converted"],
            failed=self._counts["failed"],
            skipped=self._counts["skipped"],
        )

    @contextmanager
    def paused(self) -> Generator[None]:
        """Give an interactive prompt control of the terminal until it returns."""
        with self._lock:
            live = self._live
            if live is not None:
                live.stop()
            try:
                yield
            finally:
                if live is not None:
                    live.start(refresh=True)

    @override
    def on_started(self, event: ItemStarted) -> None:
        task = self._row_bars.add_task(self._row_name(event.src), total=1.0, stage="starting")
        self._rows[event.index] = task
        self._fractions[event.index] = 0.0
        self._refresh()
        self._arm()

    @override
    def on_progress(self, event: ItemProgress) -> None:
        if (task := self._rows.get(event.index)) is None:
            return
        self._row_bars.update(task, completed=event.fraction, stage=event.stage)
        self._fractions[event.index] = event.fraction
        self._refresh()

    @override
    def on_item(self, event: ItemFinished) -> None:
        if (task := self._rows.pop(event.index, None)) is not None:
            self._row_bars.remove_task(task)
        self._fractions.pop(event.index, None)
        if event.status in self._counts:
            self._counts[event.status] += 1
        if event.status != "not_started":
            self._finished_items += 1
            if event.index in self._todo:
                self._done_bytes += self.plan.items[event.index].input_size or 0
        self._refresh()
        if self.should_show(event):
            self._console.print(self._item_line(event))

    def _item_line(self, event: ItemFinished) -> Text:
        path = self._line_name(self.plan.items[event.index].src)
        if event.status != "converted":
            style = _STATUS_STYLE[event.status]
            message = event.message or event.code or ""
            return Text.assemble(
                (f"{_STATUS_GLYPH[event.status]} ", style), f"{path:<{self._pad}}  {message}"
            )
        pct = _percent(event.input_size, event.output_size)
        colour = (
            "green"
            if pct is not None and pct < 0
            else "yellow"
            if pct is not None and pct > 0
            else ""
        )
        output = event.output.name if event.output else ""
        return Text.assemble(
            ("✓ ", "green"),
            f"{path:<{self._pad}} → {output}  ",
            (_percent_text(pct), colour),
            _report_text(event),
        )

    @override
    def close(self, command: Sequence[str]) -> None:
        if self._timer is not None:
            self._timer.cancel()
        with self._lock:
            self._closed = True
            if self._live is not None:
                self._live.stop()
                self._live = None
        self._out.print(Text(self.summary_text(ascii_only=False)))
        for status, line in self.problem_lines(ascii_only=False):
            self._out.print(Text(line, style=_STATUS_STYLE[status]))
        for line in self.note_lines(ascii_only=False):
            self._out.print(Text(line))
        if (hint := self.hint(command, self._out.width)) is not None:
            self._out.print(Text(hint, style="dim"))


def batch_output(mode: Mode, plan: BatchPlan, *, verbose: bool) -> BatchOutput:
    """The listener that shows a batch in `mode`."""
    match mode:
        case Mode.RICH:
            return RichOutput(plan, verbose=verbose)
        case Mode.PLAIN:
            return PlainOutput(plan, verbose=verbose)
        case Mode.JSON:
            return JsonOutput(plan, verbose=verbose)
        case Mode.QUIET:
            return QuietOutput(plan, verbose=verbose)


def _plan_line(item: BatchItem, root: Path | None, out_root: Path | None) -> str:
    """One dry-run line, ASCII only: `a.png -> a.webp  (image, quality=80)`, or why not.

    The source is shown under `root`, the output under `out_root`, so `sub/x.png -> sub/x.jpg`
    and `x.png -> x.jpg` never look like the same output.
    """
    src = shorten(item.src, root, _UNBOUNDED, ascii_only=True)
    if item.outcome is not None:
        status = "skipped" if isinstance(item.outcome, Skipped) else "failed"
        return f"{status} {src}  {item.outcome.message}"
    output = "" if item.output is None else shorten(item.output, out_root, _UNBOUNDED)
    details = [
        str(item.converter),
        *(f"{k}={option_value(v)}" for k, v in item.options.items() if v is not None),
    ]
    line = f"{src} -> {output}  ({', '.join(details)})"
    return f"{line}  (original to trash)" if item.in_place else line


def _plan_entry(item: BatchItem) -> dict[str, object]:
    outcome = item.outcome
    match outcome:
        case None:
            status = "planned"
        case Skipped():
            status = "skipped"
        case _:
            status = "failed"
    return {
        "source": str(item.src),
        "output": str(item.output) if item.output is not None else None,
        "status": status,
        "converter": item.converter,
        "options": item.options,
        "code": outcome.code if outcome is not None else None,
        "message": outcome.message if outcome is not None else None,
        "in_place": item.in_place,
    }


def print_plan(mode: Mode, plan: BatchPlan, *, out_dir: Path | None = None) -> None:
    """`--dry-run` for a batch: one line per item, or one JSON object; nothing when quiet.

    Outputs are shown relative to `out_dir` (`-o`), else to the folder the inputs share.
    """
    match mode:
        case Mode.QUIET:
            return
        case Mode.JSON:
            body = {"target": plan.target, "items": [_plan_entry(item) for item in plan.items]}
            click.echo(json.dumps(body, default=str))
        case _:
            root = shared_root([item.src for item in plan.items])
            for item in plan.items:
                safe_echo(_plan_line(item, root, root if out_dir is None else out_dir))
