"""Running a batch plan: in this process for one job, else in a process pool.

The runner and the display meet only through batch events: `run_batch` emits them to one
listener and never prints. In a pool, every event goes through one queue that a thread in this
process drains, so each item's events reach the listener in order and from one thread.
"""

import importlib
import os
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass, field
from multiprocessing import Manager
from typing import TYPE_CHECKING, Any, Protocol

from convertly_cli.common.output import configure_logging
from convertly_core.engine import (
    ItemFinished,
    ItemProgress,
    ItemStarted,
    Tally,
    guarded_listener,
    planned_events,
)
from convertly_core.engine.conversion import convert
from convertly_core.errors import ConvertlyError
from convertly_core.framework import registry

if TYPE_CHECKING:
    import queue
    from concurrent.futures import Executor, Future
    from pathlib import Path

    from convertly_core.engine import (
        BatchEvent,
        BatchFinished,
        BatchItem,
        BatchListener,
        BatchPlan,
    )
    from convertly_core.framework.progress import Progress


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


@dataclass(frozen=True, slots=True)
class ItemResult:
    """How one item went: its output, or the core error's `code` and `message`."""

    index: int
    output: Path | None
    output_size: int | None
    seconds: float
    code: str | None
    message: str | None


def run_batch(  # noqa: PLR0913 - everything is keyword-only
    plan: BatchPlan,
    *,
    jobs: int,
    fail_fast: bool,
    keep_times: bool,
    verbose: bool,
    log_file: Path | None,
    on_event: BatchListener,
) -> BatchFinished:
    """Convert every todo item of `plan`, telling `on_event` how it goes.

    Emits `planned_events(plan)` first, then `ItemStarted`, `ItemProgress`* and `ItemFinished`
    per item, and `BatchFinished` last, also after `fail_fast` stopped the batch or Ctrl+C, which
    is re-raised after it. Items that never ran finish as `not_started`. With `jobs == 1` or a
    single item left, items run in this process; otherwise in a pool of `jobs` processes, whose
    logging is set up from `verbose` and `log_file`.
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
    )
    interrupt: KeyboardInterrupt | None = None
    try:
        if jobs == 1 or len(plan.todo) <= 1:
            _run_here(batch, emitter)
        else:
            _run_pool(batch, emitter, jobs=jobs, verbose=verbose, log_file=log_file)
    except KeyboardInterrupt as exc:
        interrupt = exc
    for index in plan.todo:
        if index not in batch.reported:
            emitter.put(_not_started(index, plan.items[index]))
    finished = emitter.tally.finished(interrupted=interrupt is not None)
    emitter.put(finished)
    if interrupt is not None:
        raise interrupt
    return finished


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
    reported: set[int] = field(default_factory=set)

    def task(self, index: int) -> ItemTask:
        item = self.plan.items[index]
        if item.output is None:  # planned items always have one; a todo item is planned
            raise ValueError(f"item {index} has no output")
        return ItemTask(
            index=index,
            src=item.src,
            target=self.plan.target,
            options=item.options,
            output=item.output,
            replace=item.replace,
        )

    def started(self, index: int) -> ItemStarted:
        return ItemStarted(index=index, src=self.plan.items[index].src)

    def finish(self, result: ItemResult, sink: _Sink) -> None:
        """Report `result`; after a failure with `fail_fast`, start nothing more."""
        item = self.plan.items[result.index]
        if result.output is not None and self.keep_times:
            _keep_times(item.src, result.output)
        self.reported.add(result.index)
        sink.put(_finished(item, result))
        if result.code is not None and self.fail_fast:
            self.stopped = True


def _run_here(batch: _Batch, emitter: _Emitter) -> None:
    for index in batch.plan.todo:
        if batch.stopped:
            return
        emitter.put(batch.started(index))
        batch.finish(_run_item(batch.task(index), emitter), emitter)


def _run_pool(
    batch: _Batch, emitter: _Emitter, *, jobs: int, verbose: bool, log_file: Path | None
) -> None:
    with Manager() as manager:
        events: queue.Queue[Any] = manager.Queue()
        drain = threading.Thread(target=_drain, args=(events, emitter), daemon=True)
        drain.start()
        try:
            with ProcessPoolExecutor(
                max_workers=jobs, initializer=_init_worker, initargs=(verbose, log_file)
            ) as pool:
                _Dispatcher(batch, pool, events, jobs).run()
        finally:
            events.put(None)
            drain.join()


def _drain(events: queue.Queue[Any], emitter: _Emitter) -> None:
    """Pass every queued event to the emitter until the `None` that ends the batch."""
    while (event := events.get()) is not None:
        emitter.put(event)


def _init_worker(verbose: bool, log_file: Path | None) -> None:  # noqa: FBT001 - initargs
    """Pool initializer: register the converters and log like the parent."""
    importlib.import_module("convertly_core.converters")
    configure_logging(verbose=verbose, log_file=log_file)


class _Dispatcher:
    """Keeps at most `jobs` items in the pool, and at most one with a `slow` converter."""

    def __init__(self, batch: _Batch, pool: Executor, events: queue.Queue[Any], jobs: int) -> None:
        self._batch = batch
        self._pool = pool
        self._events = events
        self._jobs = jobs
        self._pending = deque(batch.plan.todo)
        self._running: dict[Future[ItemResult], int] = {}
        self._slow = _slow_items(batch.plan)

    def run(self) -> None:
        try:
            while True:
                if not self._batch.stopped:
                    self._fill()
                if not self._running:
                    return
                done, _ = wait(self._running, return_when=FIRST_COMPLETED)
                for future in done:
                    del self._running[future]
                    self._batch.finish(future.result(), self._events)
        except KeyboardInterrupt:
            self._settle()
            raise

    def _fill(self) -> None:
        for index in list(self._pending):
            if len(self._running) >= self._jobs:
                return
            if index in self._slow and not self._slow.isdisjoint(self._running.values()):
                continue
            self._pending.remove(index)
            self._events.put(self._batch.started(index))
            task = self._batch.task(index)
            self._running[self._pool.submit(_run_item, task, self._events)] = index

    def _settle(self) -> None:
        """After Ctrl+C: report the running items that still finished converting."""
        done, _ = wait(self._running)
        for future in done:
            if not future.cancelled() and future.exception() is None:
                self._batch.finish(future.result(), self._events)


def _slow_items(plan: BatchPlan) -> set[int]:
    queues = {cls.name: cls.queue for cls in registry.classes()}
    return {i for i in plan.todo if queues.get(plan.items[i].converter or "") == "slow"}


def _run_item(task: ItemTask, events: _Sink) -> ItemResult:
    """Convert one item, sending its progress to `events`; runs in this process or a child."""
    started = time.perf_counter()

    def report(progress: Progress) -> None:
        events.put(ItemProgress(index=task.index, fraction=progress.fraction, stage=progress.stage))

    try:
        result = convert(
            task.src,
            task.target,
            task.options,
            out_dir=task.output.parent,
            name=task.output.name,
            overwrite=task.replace,
            progress=report,
        )
    except ConvertlyError as err:
        return ItemResult(task.index, None, None, time.perf_counter() - started, err.code, str(err))
    seconds = time.perf_counter() - started
    return ItemResult(task.index, result.output, result.output.stat().st_size, seconds, None, None)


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


def _keep_times(source: Path, output: Path) -> None:
    """`--keep-times`: the result takes the source's access and modification times."""
    st = source.stat()
    os.utime(output, (st.st_atime, st.st_mtime))
