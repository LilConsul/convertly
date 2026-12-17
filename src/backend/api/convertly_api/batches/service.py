"""Submitting batches and reading them back. A batch is a thin index over ordinary conversions.

Pairs are planned by the CLI's batch rules (`convertly_core.engine.batch.plan_pairs`): options
apply where they fit (a converter that lacks one, or rejects its value, leaves it out), a
same-format or unsupported pair is skipped and a pair no worker can run fails on its own rather
than refusing the batch, and only a value every converter rejects, or an option none has,
refuses it. Each pair is validated once, by `plan_pairs`. Pairs that become the same conversion
once fitted are one item. Nothing is stored before every pair is planned. Items over the
session's free active slots are created ``held``; the scheduler releases them as slots free up.
"""

import json
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from convertly_api.batches import repository
from convertly_api.batches.archive import Entry
from convertly_api.common.errors import (
    ApiError,
    BatchNotFinishedHttpError,
    BatchTooLargeHttpError,
    ErrorCode,
    ErrorOut,
    ErrorTargetOut,
    InvalidFieldHttpError,
    ItemHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    OpenBatchesLimitHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.handlers import core_errors_out
from convertly_api.common.ids import new_id
from convertly_api.common.pagination import Cursor, PageStart, Window, walk_index, window_of
from convertly_api.conversions import service as conversions
from convertly_api.files import repository as files
from convertly_api.system import repository as workers
from convertly_core import InvalidOptionsError
from convertly_core.engine.batch import number_clashes, plan_pairs
from convertly_core.engine.conversion import CheckedConversion
from convertly_core.infra import keys
from convertly_core.infra.batches import summarize_batch
from convertly_core.infra.reads import load_conversions
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    SkippedPair,
    now_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_api.batches.schemas import BatchIn
    from convertly_api.sessions.service import Session
    from convertly_api.system.repository import Capabilities
    from convertly_core.engine.batch import PairPlan
    from convertly_core.infra.records import FileRecord


def _canonical(options: dict[str, JsonValue]) -> str:
    return json.dumps(options, sort_keys=True)


@dataclass(frozen=True, slots=True)
class _Pair:
    """One requested item: where it is in the body, its file, target and options.

    `options_path` is where its options come from: ``""`` for the batch's, else ``items[i]``.
    """

    path: str
    file_id: str
    target: str
    options: dict[str, JsonValue]
    options_path: str = ""


@dataclass(frozen=True, slots=True)
class _Fitted:
    """A pair with its plan: the converter and the options it keeps, or why it is skipped."""

    pair: _Pair
    plan: PairPlan[JsonValue]

    @property
    def identity(self) -> tuple[str, str, str]:
        """What makes two items the same conversion: file, target and the options kept."""
        return self.pair.file_id, self.plan.target, _canonical(self.plan.options)


def _pairs(body: BatchIn) -> list[_Pair]:
    """Every (file, target) pair the body asks for, in order, each named by its path."""
    defaults = body.options or {}
    if body.file_ids is not None:
        targets = body.targets or []
        return [
            _Pair(f"file_ids[{index}]", file_id, target, defaults)
            for index, file_id in enumerate(body.file_ids)
            for target in targets
        ]
    pairs: list[_Pair] = []
    for index, item in enumerate(body.items or []):
        targets = item.targets or body.targets
        if targets is None:
            raise InvalidFieldHttpError(
                "This item has no target: give `targets` on it or on the batch.",
                target=ErrorTargetOut(type="field", name=f"items[{index}].targets"),
            )
        options = item.options if item.options is not None else defaults
        where = f"items[{index}]" if item.options is not None else ""
        pairs += [
            _Pair(f"items[{index}]", item.file_id, target, options, where) for target in targets
        ]
    return pairs


def _unique[T](entries: list[T], identity: Callable[[T], object]) -> list[T]:
    """`entries` without repeats of the same identity; the first one stays."""
    seen: dict[object, T] = {}
    for entry in entries:
        seen.setdefault(identity(entry), entry)
    return list(seen.values())


def _prefixed(errors: list[ErrorOut], path: str) -> list[ErrorOut]:
    """`errors` with each target named under the item's path."""
    named = []
    for error in errors:
        name = path if error.target is None else f"{path}.{error.target.name}"
        target = ErrorTargetOut(type="field", name=name)
        named.append(error.model_copy(update={"target": target}))
    return named


async def _sources(
    redis: Redis, pairs: list[_Pair], *, owner: str, now: int
) -> dict[str, FileRecord]:
    """The source file of every pair, read at once; ``404`` when one is gone or another's."""
    file_ids = list(dict.fromkeys(pair.file_id for pair in pairs))
    found: dict[str, FileRecord] = {}
    for file_id, source in zip(file_ids, await files.load_files(redis, file_ids), strict=True):
        if source is None or source.owner != owner or source.expired(now=now):
            raise NotFoundHttpError("File")
        found[file_id] = source
    return found


def _fit(pairs: list[_Pair], sources: dict[str, FileRecord]) -> list[_Fitted]:
    """Plan every pair by the CLI's batch rules, each group of pairs sharing options together.

    Raises:
        ItemHttpError: An option no converter has, or a value every one rejects; named under
            ``items[i]`` when the options are that item's own.
    """
    groups: dict[str, list[int]] = {}
    for index, pair in enumerate(pairs):
        groups.setdefault(_canonical(pair.options), []).append(index)
    planned: dict[int, PairPlan[JsonValue]] = {}
    for indexes in groups.values():
        first = pairs[indexes[0]]
        formats = [(sources[pairs[index].file_id].format, pairs[index].target) for index in indexes]
        try:
            plans = plan_pairs(formats, first.options)
        except InvalidOptionsError as exc:
            status, errors = core_errors_out(exc)
            named = _prefixed(errors, first.options_path) if first.options_path else errors
            raise ItemHttpError(status, named) from None
        planned.update(zip(indexes, plans, strict=True))
    return [_Fitted(pair, planned[index]) for index, pair in enumerate(pairs)]


def _not_run(fitted: _Fitted, code: str, message: str) -> SkippedPair:
    return SkippedPair(
        file_id=fitted.pair.file_id, target=fitted.plan.target, code=code, message=message
    )


@dataclass(frozen=True, slots=True)
class _Items:
    """What the batch's planned pairs became."""

    new: list[ConversionRecord]  # to store, stage held
    order: list[str]  # every item id in submit order, reused ones included
    failed: list[SkippedPair]  # pairs no worker can run


async def _plan_items(  # noqa: PLR0913 - keyword-only: the context of the plan
    redis: Redis,
    todo: list[_Fitted],
    sources: dict[str, FileRecord],
    *,
    batch_id: str,
    owner: str,
    now: int,
    capable: Capabilities,
) -> _Items:
    """Each pair as a conversion (`conversions.plan_item`) with the converter `plan_pairs` found.

    A pair no worker can run fails on its own, as a failed item does in the CLI.
    """
    items = _Items(new=[], order=[], failed=[])
    for fitted in todo:
        plan = fitted.plan
        if plan.converter is None or plan.queue is None:
            continue  # skipped: never in `todo`
        checked = CheckedConversion(
            target=plan.target,
            converter=plan.converter,
            queue=plan.queue,
            options=dict(plan.options),
        )
        source = sources[fitted.pair.file_id]
        try:
            planned = await conversions.plan_item(
                redis, source, checked, plan.options, owner=owner, now=now, capable=capable
            )
        except MissingToolHttpError as exc:
            items.failed.append(_not_run(fitted, ErrorCode.MISSING_TOOL, exc.errors[0].message))
            continue
        record = planned.record
        if not planned.reused:
            update = {"stage": ProgressStage.HELD, "batch": batch_id, "queued_at": None}
            record = record.model_copy(update=update)
            items.new.append(record)
        items.order.append(record.id)
    return items


async def create(
    redis: Redis, body: BatchIn, *, owner: str, idempotency_key: str | None = None
) -> BatchRecord:
    """Validate every item, store the batch and its items, and release what fits."""
    return await conversions.idempotent(
        redis,
        owner,
        idempotency_key,
        body,
        create=lambda: _create(redis, body, owner=owner),
        load=lambda batch_id: repository.get_batch(redis, batch_id, owner=owner),
        ident=lambda record: record.id,
        namespace="batch",
    )


def _nothing_to_run(skipped: list[SkippedPair], failed: list[SkippedPair]) -> ApiError:
    """Why a batch none of whose pairs can run is refused: no worker for any, else unsupported."""
    if failed:
        return MissingToolHttpError()
    return UnsupportedHttpError(
        f"Nothing in this batch can be converted: {skipped[0]['message']}.",
        target=ErrorTargetOut(type="field", name="targets"),
    )


async def _create(redis: Redis, body: BatchIn, *, owner: str) -> BatchRecord:
    pairs = _unique(
        _pairs(body), lambda pair: (pair.file_id, pair.target, _canonical(pair.options))
    )
    if len(pairs) > settings.max_batch_items:
        raise BatchTooLargeHttpError
    now = now_ms()
    sources = await _sources(redis, pairs, owner=owner, now=now)
    if sum(source.size for source in sources.values()) > settings.batch_bytes_limit:
        raise BatchTooLargeHttpError
    # Deduped again once fitted: two pairs that differ only by an option their converter
    # leaves out are the same conversion.
    fitted = _unique(_fit(pairs, sources), lambda entry: entry.identity)
    todo = [entry for entry in fitted if entry.plan.outcome is None]
    skipped = [
        _not_run(entry, entry.plan.outcome.code, entry.plan.outcome.message)
        for entry in fitted
        if entry.plan.outcome is not None
    ]
    batch_id = new_id()
    capable = await workers.worker_converters(redis)
    items = await _plan_items(
        redis, todo, sources, batch_id=batch_id, owner=owner, now=now, capable=capable
    )
    if not items.order:
        raise _nothing_to_run(skipped, items.failed)
    batch = BatchRecord(
        id=batch_id,
        owner=owner,
        status=BatchStatus.IN_PROGRESS,
        created_at=now,
        skipped=skipped,
        failed=items.failed,
    )
    match await repository.create_batch(
        redis,
        batch,
        items.new,
        list(dict.fromkeys(items.order)),
        now=now,
        active_limit=settings.max_active_conversions,
        open_limit=settings.max_open_batches,
    ):
        case repository.CreateBatchOutcome.CREATED:
            return batch
        case repository.CreateBatchOutcome.TOO_MANY_OPEN:
            raise OpenBatchesLimitHttpError
        case _:
            raise NotFoundHttpError("File")


async def owned_batch(redis: Redis, batch_id: str, session: Session | None) -> BatchRecord:
    """The session's batch; ``404`` for anything else, another session's included."""
    if session is None:
        raise NotFoundHttpError("Batch")
    record = await repository.get_batch(redis, batch_id, owner=session.owner)
    if record is None:
        raise NotFoundHttpError("Batch")
    return record


@dataclass(frozen=True, slots=True)
class BatchView:
    """A batch's counts and one page of its items."""

    summary: BatchSummary
    window: Window[ConversionRecord]


async def view(
    redis: Redis, batch: BatchRecord, *, start: PageStart | None = None, limit: int
) -> BatchView:
    """The batch's counts (`summary_of`) and the page of items from `start`.

    Pages keep submit order and load only their own items; an item whose hash is gone is left
    out of its page (counted as failed).
    """
    ids = await repository.item_ids(redis, batch.id)
    total = len(ids)
    entries = [
        (Cursor(score=total - index, id=item_id), item_id) for index, item_id in enumerate(ids)
    ]
    page = window_of(entries, start=start, limit=limit)
    records = [record for record in await load_conversions(redis, page.items) if record is not None]
    window = Window(items=records, next=page.next, prev=page.prev)
    return BatchView(summary=await summary_of(redis, batch), window=window)


async def summary_of(redis: Redis, batch: BatchRecord) -> BatchSummary:
    """The batch's counts: those the scheduler last published, else computed from every item.

    The scheduler recounts on every change, so published counts are at most a tick old; only a
    batch too new to have any is counted here.
    """
    if batch.summary is not None:
        return batch.summary
    return summarize_batch(batch, await repository.load_items(redis, batch.id))


async def list_owned(
    redis: Redis, session: Session | None, *, start: PageStart | None, limit: int
) -> Window[tuple[BatchRecord, BatchSummary]]:
    """A page of the session's batches, newest first, each with its counts; empty without one."""
    if session is None:
        return Window(items=[], next=None, prev=None)
    window = await walk_index(
        redis,
        keys.batches_owner(session.owner),
        start=start,
        limit=limit,
        load=partial(repository.load_batches, redis),
    )
    items = [(batch, await summary_of(redis, batch)) for batch in window.items]
    return Window(items=items, next=window.next, prev=window.prev)


async def archive_entries(redis: Redis, batch: BatchRecord) -> list[Entry]:
    """The succeeded results of a final batch, uniquely named, in submit order.

    Raises:
        BatchNotFinishedHttpError: The batch still has unfinished items.
        NotFoundHttpError: No result is left to archive.
    """
    if not batch.status.finished:
        raise BatchNotFinishedHttpError
    now = now_ms()
    result_ids = [
        item.result_file
        for item in await repository.load_items(redis, batch.id)
        if item is not None
        and item.status is ConversionStatus.SUCCEEDED
        and item.result_file is not None
    ]
    results = [
        result
        for result in await files.load_files(redis, result_ids)
        if result is not None and result.owner == batch.owner and not result.expired(now=now)
    ]
    if not results:
        raise NotFoundHttpError("Archive")
    names = number_clashes([result.name for result in results])
    return [
        Entry(name=name, sha256=result.sha256, size=result.size, file_id=result.id)
        for name, result in zip(names, results, strict=True)
    ]


async def cancel(
    redis: Redis, batch_id: str, session: Session | None
) -> tuple[BatchRecord, BatchSummary, bool]:
    """Cancel every unfinished item of the session's batch; succeeded results are kept.

    One script (``cancel_batch.lua``) drops the held list and cancels each item as
    ``DELETE /conversions/{id}`` does: held and queued ones at once, a running one gets a
    cancel request its worker acts on. Returns the batch, its counts, and whether an item is
    still running. The scheduler sets the final status once nothing is left unfinished.
    """
    batch = await owned_batch(redis, batch_id, session)
    unfinished = [
        item
        for item in await repository.load_items(redis, batch.id)
        if item is not None and not item.status.finished
    ]
    running = await repository.cancel_batch(redis, batch, unfinished, now=now_ms())
    summary = summarize_batch(batch, await repository.load_items(redis, batch.id))
    return batch, summary, running > 0
