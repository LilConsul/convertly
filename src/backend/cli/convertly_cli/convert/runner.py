"""Running a batch plan: in this process for one job, else in a process pool.

The runner and the display meet only through batch events: `run_batch` emits them to one
listener, always from the calling thread, and never prints. Pool children send their progress
through a manager queue that the calling thread empties while it waits, and before it reports an
item finished, so each item's events arrive in order.

Ctrl+C is accepted only while the batch waits on a conversion; elsewhere it is held until the
next wait, so no event is half sent and no submitted item goes untracked. The first one stops
the batch; later ones are ignored while it winds down, which takes at most `_STOP_GRACE_SECONDS`.
"""

import contextlib
import importlib
import logging
import os
import queue
import signal
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field, replace
from multiprocessing import Manager
from typing import TYPE_CHECKING, Any, Protocol

from convertly_cli.common.output import configure_logging
from convertly_cli.convert import trash
from convertly_core.engine import (
    ItemFinished,
    ItemProgress,
    ItemStarted,
    Tally,
    guarded_listener,
    planned_events,
)
from convertly_core.engine.conversion import convert
from convertly_core.errors import ConvertlyError, PasswordRequired
from convertly_core.framework import registry

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from concurrent.futures import Future
    from pathlib import Path
    from types import FrameType

    from pydantic import SecretStr

    from convertly_core.engine import (
        BatchEvent,
        BatchFinished,
        BatchItem,
        BatchListener,
        BatchPlan,
    )
    from convertly_core.framework.models import Report
    from convertly_core.framework.progress import Progress

logger = logging.getLogger(__name__)

_POLL_SECONDS = 0.1  # how often a waiting pool run passes on progress and notices Ctrl+C
_STOP_GRACE_SECONDS = 5.0  # how long running children may finish after Ctrl+C before they end
_UNEXPECTED = "error"  # the code of an item that failed with an error core did not expect
_TRASH_FAILED = "trash_failed"  # --replace: converted, but the original could not go to the trash
_RENAME_FAILED = (
    "rename_failed"  # --replace: the original is in the trash, the result kept its staging name
)


class _Sink(Protocol):
    """Where events go: the listener in this process, or the queue from a child."""

    def put(self, event: BatchEvent, /) -> None: ...


@dataclass(frozen=True, slots=True)
class ItemTask:
    """What a child needs to convert one item; picklable."""

    index: int
    src: Path
    target: str
    options: dict[str, object]
    output: Path
    replace: bool
    in_place: bool = False


@dataclass(frozen=True, slots=True)
class ItemResult:
    """How one item went: its output, or the error's `code` and `message`."""

    index: int
    output: Path | None
    output_size: int | None
    seconds: float | None
    code: str | None
    message: str | None
    trashed: bool = False
    report: Report | None = None


def run_batch(  # noqa: PLR0913 - everything is keyword-only
    plan: BatchPlan,
    *,
    jobs: int,
    fail_fast: bool,
    keep_times: bool,
    verbose: bool,
    log_file: Path | None,
    on_event: BatchListener,
    ask_password: Callable[[Path], SecretStr] | None = None,
) -> BatchFinished:
    """Convert every todo item of `plan`, telling `on_event` how it goes.

    Emits `planned_events(plan)` first, then `ItemStarted`, `ItemProgress`* and `ItemFinished`
    per item, and `BatchFinished` last. Whatever happens (a failing item, a broken pool,
    `fail_fast`, Ctrl+C), every todo item gets exactly one `ItemFinished` (`not_started` if it
    never finished) and `BatchFinished` comes last, before a KeyboardInterrupt is re-raised.
    With `jobs == 1` or a single item left, items run in this process; otherwise in a pool of
    `jobs` processes, whose logging is set up from `verbose` and `log_file`.
    """
    emitter = _Emitter(guarded_listener(on_event))
    planned = planned_events(plan)
    for event in planned:
        emitter.put(event)
    batch = _Batch(
        plan,
        fail_fast=fail_fast,
        keep_times=keep_times,
        stopped=fail_fast and any(e.status == "failed" for e in planned),
        ask_password=ask_password,
    )
    interrupts = _Interrupts()
    stop: BaseException | None = None
    with interrupts.installed():
        try:
            if jobs == 1 or len(plan.todo) <= 1:
                _run_here(batch, emitter, interrupts)
            else:
                _run_pool(batch, emitter, interrupts, jobs=jobs, log=(verbose, log_file))
        except BaseException as exc:  # noqa: BLE001 - re-raised below, after the summary
            stop = exc
            interrupts.pressed = True
        finished = _wind_up(batch, emitter, interrupted=interrupts.pressed)
    if stop is not None:
        raise stop
    if interrupts.pressed:  # Ctrl+C after the last wait: still an interrupted batch
        raise KeyboardInterrupt
    return finished


def _wind_up(batch: _Batch, emitter: _Emitter, *, interrupted: bool) -> BatchFinished:
    """Finish the items that never finished as `not_started`, then emit `BatchFinished`."""
    for index in batch.plan.todo:
        if index not in batch.reported:
            batch.reported.add(index)
            emitter.put(_not_started(index, batch.plan.items[index]))
    finished = emitter.tally.finished(interrupted=interrupted)
    emitter.put(finished)
    return finished


class _Interrupts:
    """Ctrl+C during a batch: raised only inside `window()`, once; held or ignored elsewhere."""

    def __init__(self) -> None:
        self.pressed = False
        self._open = False

    @contextlib.contextmanager
    def installed(self) -> Generator[None]:
        """Handle SIGINT here while the batch runs (only the main thread can)."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        previous = signal.signal(signal.SIGINT, self._handle)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, previous)

    @contextlib.contextmanager
    def window(self) -> Generator[None]:
        """Where Ctrl+C may raise: a Ctrl+C held since the last window raises on entry."""
        if self.pressed:
            raise KeyboardInterrupt
        self._open = True
        try:
            yield
        finally:
            self._open = False

    def _handle(self, _signum: int, _frame: FrameType | None) -> None:
        if self.pressed:
            return  # already stopping
        self.pressed = True
        if self._open:
            raise KeyboardInterrupt


class _Emitter:
    """Counts each event, then passes it to the listener."""

    def __init__(self, notify: BatchListener) -> None:
        self._notify = notify
        self.tally = Tally()

    def put(self, event: BatchEvent, /) -> None:
        self.tally.add(event)
        self._notify(event)


@dataclass(slots=True)
class _Batch:
    """The plan being run and what has happened to it so far."""

    plan: BatchPlan
    fail_fast: bool
    keep_times: bool
    stopped: bool
    ask_password: Callable[[Path], SecretStr] | None
    reported: set[int] = field(default_factory=set)

    def task(self, index: int) -> ItemTask:
        item = self.plan.items[index]
        if item.output is None:  # planned items always have one; a todo item is planned
            raise ValueError(f"item {index} has no output")
        return ItemTask(
            index=index,
            src=item.src,
            target=self.plan.target,
            options=item.options | item.secrets,
            output=item.output,
            replace=item.replace,
            in_place=item.in_place,
        )

    def started(self, index: int) -> ItemStarted:
        return ItemStarted(index=index, src=self.plan.items[index].src)

    def password_retry(self, task: ItemTask, result: ItemResult) -> ItemTask | None:
        """Ask in the caller's terminal before retrying an encrypted PDF once."""
        if (
            self.ask_password is None
            or result.code != PasswordRequired.code
            or "password" in task.options
        ):
            return None
        return replace(task, options={**task.options, "password": self.ask_password(task.src)})

    def finish(self, result: ItemResult, emitter: _Emitter) -> None:
        """Report `result`; after a failure with `fail_fast`, start nothing more."""
        item = self.plan.items[result.index]
        if self.keep_times:
            result = _with_times(item.src, result)
        if item.in_place and result.code is None:
            result = _with_trash(item.src, result)
        self.reported.add(result.index)
        emitter.put(_finished(item, result))
        if result.code is not None and self.fail_fast:
            self.stopped = True


def _run_here(batch: _Batch, emitter: _Emitter, interrupts: _Interrupts) -> None:
    for index in batch.plan.todo:
        if batch.stopped:
            return
        emitter.put(batch.started(index))
        task = batch.task(index)
        try:
            with interrupts.window():
                result = _run_item(task, emitter)
                if retry := batch.password_retry(task, result):
                    result = _run_item(retry, emitter)
        except Exception as exc:  # noqa: BLE001 - one item's bug must not end the batch
            result = _unexpected(index, exc)
        batch.finish(result, emitter)


def _run_pool(
    batch: _Batch,
    emitter: _Emitter,
    interrupts: _Interrupts,
    *,
    jobs: int,
    log: tuple[bool, Path | None],
) -> None:
    with Manager() as manager:
        pool = ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker, initargs=log)
        dispatcher = _Dispatcher(batch, emitter, pool=pool, events=manager.Queue(), jobs=jobs)
        try:
            dispatcher.run(interrupts)
        except BaseException:
            dispatcher.stop()
            raise
        pool.shutdown(wait=True)


def _init_worker(verbose: bool, log_file: Path | None) -> None:  # noqa: FBT001 - initargs
    """Pool initializer: register the converters and log like the parent."""
    importlib.import_module("convertly_core.converters")
    configure_logging(verbose=verbose, log_file=log_file)


class _Dispatcher:
    """Keeps at most `jobs` items in the pool, and at most one with a `slow` converter."""

    def __init__(
        self,
        batch: _Batch,
        emitter: _Emitter,
        *,
        pool: ProcessPoolExecutor,
        events: queue.Queue[Any],
        jobs: int,
    ) -> None:
        self._batch = batch
        self._emitter = emitter
        self._pool = pool
        self._events = events
        self._jobs = jobs
        self._pending = deque(batch.plan.todo)
        self._running: dict[Future[ItemResult], ItemTask] = {}
        self._slow = _slow_items(batch.plan)

    def run(self, interrupts: _Interrupts) -> None:
        while True:
            if not self._batch.stopped:
                self._fill()
            if not self._running:
                return
            with interrupts.window():
                done, _ = wait(self._running, timeout=_POLL_SECONDS, return_when=FIRST_COMPLETED)
            self._pump()
            for future in done:
                self._collect(future, interrupts)

    def stop(self) -> None:
        """Cancel what has not started, report what still finishes in time, end the rest."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        done, _ = wait(self._running, timeout=_STOP_GRACE_SECONDS)
        self._pump()
        for future in done:
            if not future.cancelled() and future.exception() is None:
                self._batch.finish(future.result(), self._emitter)
        self._pool.terminate_workers()

    def _fill(self) -> None:
        for index in list(self._pending):
            if len(self._running) >= self._jobs:
                return
            if index in self._slow and any(
                task.index in self._slow for task in self._running.values()
            ):
                continue
            self._pending.remove(index)
            self._emitter.put(self._batch.started(index))
            task = self._batch.task(index)
            self._running[self._pool.submit(_run_item, task, self._events)] = task

    def _pump(self) -> None:
        """Pass on the progress the children queued so far."""
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return
            self._emitter.put(event)

    def _collect(self, future: Future[ItemResult], interrupts: _Interrupts) -> None:
        task = self._running.pop(future)
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - the child's error, or a broken pool
            result = _unexpected(task.index, exc)
            if isinstance(exc, BrokenProcessPool):
                self._batch.stopped = True
        else:
            if result.code == PasswordRequired.code and not self._batch.stopped:
                with interrupts.window():
                    retry = self._batch.password_retry(task, result)
                if retry is not None:
                    self._running[self._pool.submit(_run_item, retry, self._events)] = retry
                    return
        self._batch.finish(result, self._emitter)


def _slow_items(plan: BatchPlan) -> set[int]:
    queues = {cls.name: cls.queue for cls in registry.classes()}
    return {i for i in plan.todo if queues.get(plan.items[i].converter or "") == "slow"}


def _run_item(task: ItemTask, events: _Sink) -> ItemResult:
    """Convert one item, sending its progress to `events`; runs in this process or a child."""
    started = time.perf_counter()

    def report(progress: Progress) -> None:
        events.put(ItemProgress(index=task.index, fraction=progress.fraction, stage=progress.stage))

    # --replace into the same format: write next to the original under a hidden name, which
    # takes the original's place once the original is in the trash (`_with_trash`).
    output = trash.staging_path(task.src) if task.in_place and task.output == task.src else None
    try:
        result = convert(
            task.src,
            task.target,
            task.options,
            out_dir=task.output.parent,
            name=(output or task.output).name,
            overwrite=task.replace or output is not None,
            progress=report,
        )
    except ConvertlyError as err:
        return ItemResult(task.index, None, None, time.perf_counter() - started, err.code, str(err))
    seconds = time.perf_counter() - started
    return ItemResult(
        task.index,
        result.output,
        result.output.stat().st_size,
        seconds,
        None,
        None,
        report=result.report,
    )


def _unexpected(index: int, exc: Exception) -> ItemResult:
    """A failed result for an error core did not expect, logged with its traceback."""
    logger.error(f"Converting item {index} failed unexpectedly", exc_info=exc)
    return ItemResult(index, None, None, None, _UNEXPECTED, f"unexpected error: {exc}")


def _with_times(src: Path, result: ItemResult) -> ItemResult:
    """`result` after giving its output the source's times; failed if that is impossible."""
    if result.output is None:
        return result
    try:
        keep_times(src, result.output)
    except OSError as exc:
        return _unexpected(result.index, exc)
    return result


def _with_trash(src: Path, result: ItemResult) -> ItemResult:
    """`--replace`: move `src` to the trash after its result is written; failed if impossible."""
    if result.output is None:
        return result
    try:
        final = trash.replace_original(src, result.output)
    except trash.NotRenamedError as exc:
        message = (
            f"{src.name} was moved to the trash, but the result could not take its name "
            f"({exc.strerror}); it is at {result.output.name}"
        )
        return replace(result, code=_RENAME_FAILED, message=message, trashed=True)
    except Exception as exc:  # send2trash is platform code: one item fails, not the batch
        if not isinstance(exc, OSError):
            logger.exception("moving %s to the trash failed unexpectedly", src.name)
        reason = (exc.strerror if isinstance(exc, OSError) else None) or str(exc)
        message = f"converted, but could not move {src.name} to the trash: {reason}"
        if result.output == trash.staging_path(src):
            message += f" (result kept as {result.output.name})"
        return replace(result, code=_TRASH_FAILED, message=message)
    return replace(result, output=final, trashed=True)


def _finished(item: BatchItem, result: ItemResult) -> ItemFinished:
    return ItemFinished(
        index=result.index,
        status="converted" if result.code is None else "failed",
        output=result.output,
        code=result.code,
        message=result.message,
        input_size=item.input_size,
        output_size=result.output_size,
        seconds=result.seconds,
        trashed=result.trashed,
        report=result.report,
    )


def _not_started(index: int, item: BatchItem) -> ItemFinished:
    return ItemFinished(
        index=index,
        status="not_started",
        output=None,
        code=None,
        message=None,
        input_size=item.input_size,
        output_size=None,
        seconds=None,
    )


def keep_times(source: Path, output: Path) -> None:
    """`--keep-times`: the result takes the source's access and modification times."""
    st = source.stat()
    os.utime(output, (st.st_atime, st.st_mtime))
