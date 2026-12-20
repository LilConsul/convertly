"""The batch path of `convert`: several files, globs or folders, converted in one run (spec 5).

Inputs are expanded, a target picked, the typed options parsed for every converter of the
batch and the batch planned in core before any work starts; every mistake found so far stops
the command with today's usage errors. Then the runner converts the plan while one output
listener shows it, and the exit status says how it went (spec 5.8).
"""

import os
import sys
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, NoReturn

import click

from convertly_cli.common import notify
from convertly_cli.common.detection import detect_source
from convertly_cli.common.exit_codes import CliCode, exit_status
from convertly_cli.common.output import Failure, Mode
from convertly_cli.convert import notices, prompts, suggest, undo
from convertly_cli.convert.batch_options import options_by_converter
from convertly_cli.convert.batch_output import RichOutput, batch_output, print_plan
from convertly_cli.convert.command import TARGET_MISSING, converter_class
from convertly_cli.convert.inputs import InputsError, expand
from convertly_cli.convert.runner import run_batch
from convertly_cli.install import offer
from convertly_core.engine import Failed, ItemFinished, Skipped, plan_batch
from convertly_core.errors import ConvertlyError, ErrorCode, SkipCode

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pydantic import SecretStr

    from convertly_cli.common.output import Printer
    from convertly_cli.convert.batch_output import BatchOutput
    from convertly_core.engine import (
        BatchEvent,
        BatchFinished,
        BatchInput,
        BatchPlan,
        ExistingPolicy,
    )

_NOTHING_TO_DO = frozenset({SkipCode.UNSUPPORTED, SkipCode.SAME_FORMAT, SkipCode.UNKNOWN_FORMAT})
"""Skip reasons that mean the user's request could not happen for that file (exit 2 if all)."""


@dataclass(frozen=True, slots=True)
class BatchRequest:
    """What the user asked of a batch: `convert`'s flags, after the single-file checks."""

    files: tuple[Path, ...]
    target: str | None
    output_dir: Path | None
    existing: ExistingPolicy
    recursive: bool
    literal: bool
    jobs: int | None
    name: str | None
    fail_fast: bool
    in_place: bool
    dry_run: bool
    keep_times: bool
    open_: bool
    reveal: bool
    notify_tag: str | None  # the tag of this run's notices; None without --notify
    undoable: bool  # place the new files with the shell's copy, for Explorer's Ctrl+Z
    verbose: bool
    log_file: Path | None
    can_prompt: bool


def run_batch_command(ctx: click.Context, printer: Printer, request: BatchRequest) -> NoReturn:
    """Convert every input of `request`, then exit with the batch's status."""
    if request.open_:
        printer.fail(
            Failure(CliCode.USAGE, "--open works with one file; use --reveal", [], [], None)
        )
    inputs = _inputs(request, printer)
    sources = [detect_source(item.src) for item in inputs]
    target = _target(request, inputs, sources, printer)
    classes = {cls for source in sources if (cls := converter_class(source, target)) is not None}
    options = options_by_converter(ctx.args, classes)
    if isinstance(options, Failure):
        printer.fail(options)
    if not request.dry_run:
        # A file already in the target format is skipped, so it needs no program.
        used = {
            cls
            for source in set(sources)
            if (source != target or request.in_place)
            and (cls := converter_class(source, target)) is not None
        }
        offer.ensure(used, printer, can_prompt=request.can_prompt)
    try:
        plan = plan_batch(
            inputs,
            target,
            options,
            out_dir=request.output_dir,
            name=request.name,
            existing=request.existing,
            in_place=request.in_place,
        )
    except ConvertlyError as err:
        printer.fail(suggest.failure_from(err, file_name=None, typed=target))
    if request.dry_run:
        print_plan(printer.mode, plan, out_dir=request.output_dir)
        sys.exit(_status(plan, failed=sum(isinstance(i.outcome, Failed) for i in plan.items)))
    tag = request.notify_tag
    if tag is not None and plan.todo:
        todo = [plan.items[i] for i in plan.todo]
        folders = [(item.output or item.src).parent for item in todo]
        notify.start(
            replace(notices.starting([i.src for i in todo], plan.target, folders), tag=tag)
        )
    status, listener = _run(plan, request, printer.mode)
    where = _placed(listener) if request.undoable else {}
    if tag is not None:
        notice = notices.with_kept(notices.batch(listener.items, plan), undo.kept_aside(where))
        notify.show(replace(notice, tag=tag))
    if request.reveal and listener.path is not None:
        click.launch(str(where.get(listener.path, listener.path)), locate=True)
    sys.exit(status)


def _placed(listener: _FirstOutput) -> dict[Path, Path]:
    """Put the files this batch converted in place for Explorer's undo; where each one is now."""
    outputs = [
        event.output
        for event in listener.items
        if event.status == "converted" and event.output is not None
    ]
    return undo.place_undoable(outputs)


def _inputs(request: BatchRequest, printer: Printer) -> list[BatchInput]:
    """The input files; stops with a usage error when there are none.

    A folder without `-r` and a glob without a match are usage errors too.
    """
    names = [str(f) for f in request.files]
    try:
        inputs = expand(
            names,
            recursive=request.recursive,
            exclude=request.output_dir,
            literal=request.literal,
        )
    except InputsError as err:
        printer.fail(Failure(CliCode.USAGE, err.message, [], [], err.hint))
    if not inputs:
        printer.fail(
            Failure(CliCode.USAGE, f"no files to convert in {' '.join(names)}", [], [], None)
        )
    return inputs


def _target(
    request: BatchRequest,
    inputs: Sequence[BatchInput],
    sources: Sequence[str | None],
    printer: Printer,
) -> str:
    """The canonical target: the one typed (checked, with the name template), or one picked.

    Without a terminal a missing target is today's `missing_target` error, for the first file
    whose format is known.
    """
    if request.target is not None and request.target != TARGET_MISSING:
        try:  # no inputs: only the target and the name template are checked
            return plan_batch([], request.target, {}, name=request.name).target
        except ConvertlyError as err:
            printer.fail(suggest.failure_from(err, file_name=None, typed=request.target))
    can_install = offer.allowed(printer, can_prompt=request.can_prompt) and not request.dry_run
    find_targets = suggest.pickable_targets if can_install else suggest.available_targets
    counts = Counter(
        target
        for source in sources
        if source is not None
        for target in find_targets(source)
        if target != source or request.in_place  # own format: skipped, unless re-encoded in place
    )
    if not request.can_prompt or not counts:
        printer.fail(_missing_target(inputs, sources))
    return prompts.pick_batch_target(counts, len(inputs))


def _missing_target(inputs: Sequence[BatchInput], sources: Sequence[str | None]) -> Failure:
    for item, source in zip(inputs, sources, strict=True):
        if source is not None:
            return suggest.missing_target(item.src.name, source)
    return Failure(CliCode.USAGE, "--to needs a format", [], [], None)


class _FirstOutput:
    """Passes events on to the output; keeps the finished items and the first converted output."""

    def __init__(self, output: BatchOutput) -> None:
        self._output = output
        self._first: tuple[int, Path] | None = None
        self.items: list[ItemFinished] = []

    def __call__(self, event: BatchEvent) -> None:
        self._output(event)
        if not isinstance(event, ItemFinished):
            return
        self.items.append(event)
        if (
            event.status == "converted"
            and event.output is not None
            and (self._first is None or event.index < self._first[0])
        ):
            self._first = (event.index, event.output)

    @property
    def path(self) -> Path | None:
        return None if self._first is None else self._first[1]


def _run(plan: BatchPlan, request: BatchRequest, mode: Mode) -> tuple[int, _FirstOutput]:
    """Run the plan with the output of `mode`; returns its exit status and what the listener kept.

    The output is closed whatever happens, so its live display never stays up. After Ctrl+C
    the summary is printed and the KeyboardInterrupt goes on to `app.main` ("Interrupted.",
    130); with --json, whose one object is already printed, the command exits 130 silently.
    """
    output = batch_output(mode, plan, verbose=request.verbose)  # times the batch from here
    listener = _FirstOutput(output)

    def ask_password(path: Path) -> SecretStr:
        with output.paused() if isinstance(output, RichOutput) else nullcontext():
            return prompts.pdf_password(path)

    finished: BatchFinished | None = None
    try:
        finished = run_batch(
            plan,
            jobs=request.jobs or os.process_cpu_count() or 1,
            fail_fast=request.fail_fast,
            keep_times=request.keep_times,
            verbose=request.verbose,
            log_file=request.log_file,
            on_event=listener,
            ask_password=ask_password if request.can_prompt else None,
        )
    except KeyboardInterrupt:
        if mode is not Mode.JSON:
            raise
    finally:
        output.close(_command())
    if finished is None:  # interrupted with --json
        sys.exit(exit_status(CliCode.INTERRUPTED))
    password_failed = any(
        item.code in (ErrorCode.PASSWORD_REQUIRED, ErrorCode.WRONG_PASSWORD)
        for item in listener.items
    )
    status = (
        exit_status(ErrorCode.PASSWORD_REQUIRED)
        if password_failed
        else _status(plan, failed=finished.failed)
    )
    return status, listener


def _command() -> list[str]:
    """The user's command words, for the rerun hint."""
    return ["convertly", *sys.argv[1:]]


def _status(plan: BatchPlan, *, failed: int) -> int:
    """Other failed items: 4; nothing the user asked for could happen: 2; else 0 (spec 5.8).

    A dry run passes the items that failed at planning, so it exits as the real run would
    for what planning alone decides.
    """
    if failed:
        return exit_status(CliCode.BATCH_FAILED)
    if all(
        isinstance(item.outcome, Skipped) and item.outcome.code in _NOTHING_TO_DO
        for item in plan.items
    ):
        return exit_status(CliCode.USAGE)
    return 0
