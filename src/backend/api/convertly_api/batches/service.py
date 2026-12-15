"""Submitting batches and reading them back. A batch is a thin index over ordinary conversions.

Every item is validated before anything is stored, exactly as ``POST /conversions`` validates
one conversion; an invalid item refuses the whole request, its errors naming the item. Items
over the session's free active slots are created ``held``; the scheduler releases them as
slots free up.
"""

import json
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from convertly_api.batches import repository
from convertly_api.batches.archive import Entry, unique_names
from convertly_api.common.errors import (
    ApiError,
    BatchNotFinishedHttpError,
    BatchTooLargeHttpError,
    ErrorOut,
    ErrorTargetOut,
    InvalidFieldHttpError,
    ItemHttpError,
    NotFoundHttpError,
)
from convertly_api.common.handlers import core_errors_out
from convertly_api.common.ids import new_id
from convertly_api.common.pagination import Cursor, PageStart, Window, walk_index, window_of
from convertly_api.conversions import repository as conversions_repository
from convertly_api.conversions import service as conversions
from convertly_api.files import repository as files
from convertly_api.system import repository as workers
from convertly_core import ConvertlyError
from convertly_core.infra import keys
from convertly_core.infra.batches import summarize
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    now_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_api.batches.schemas import BatchIn
    from convertly_api.sessions.service import Session
    from convertly_api.system.repository import Capabilities
    from convertly_core.infra.records import FileRecord


@dataclass(frozen=True, slots=True)
class _Pair:
    """One requested item: where it is in the body, its file, target and options."""

    path: str
    file_id: str
    target: str
    options: dict[str, JsonValue]

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.file_id, self.target, json.dumps(self.options, sort_keys=True)


def _pairs(body: BatchIn) -> list[_Pair]:
    """Every (file, target) pair the body asks for, in order, each named by its path."""
    defaults = body.options or {}
    if body.file_ids is not None:
        targets = body.targets or []
        return [
            _Pair(f"file_ids[{i}]", file_id, target, defaults)
            for i, file_id in enumerate(body.file_ids)
            for target in targets
        ]
    pairs: list[_Pair] = []
    for i, item in enumerate(body.items or []):
        targets = item.targets or body.targets
        if targets is None:
            raise InvalidFieldHttpError(
                "This item has no target: give `targets` on it or on the batch.",
                target=ErrorTargetOut(type="field", name=f"items[{i}].targets"),
            )
        options = defaults if item.options is None else item.options
        pairs += [_Pair(f"items[{i}]", item.file_id, target, options) for target in targets]
    return pairs


def _unique(pairs: list[_Pair]) -> list[_Pair]:
    """The pairs without repeats of the same file, target and options; the first one stays."""
    return list({pair.identity: pair for pair in reversed(pairs)}.values())[::-1]


def _prefixed(errors: list[ErrorOut], path: str) -> list[ErrorOut]:
    """`errors` with each target named under the item's path."""
    named = []
    for error in errors:
        name = path if error.target is None else f"{path}.{error.target.name}"
        target = ErrorTargetOut(type="field", name=name)
        named.append(error.model_copy(update={"target": target}))
    return named


async def _plan(  # noqa: PLR0913 - keyword-only: the context of the plan
    redis: Redis,
    pair: _Pair,
    source: FileRecord,
    *,
    owner: str,
    now: int,
    capable: Capabilities,
) -> conversions.PlannedItem:
    """`conversions.plan_item` for one pair; its errors name the pair's path."""
    try:
        return await conversions.plan_item(
            redis, source, pair.target, pair.options, owner=owner, now=now, capable=capable
        )
    except ConvertlyError as exc:
        status, errors = core_errors_out(exc)
        raise ItemHttpError(status, _prefixed(errors, pair.path)) from None
    except ApiError as exc:
        raise ItemHttpError(exc.status_code, _prefixed(exc.errors, pair.path)) from None


async def _sources(
    redis: Redis, pairs: list[_Pair], *, owner: str, now: int
) -> dict[str, FileRecord]:
    """The source file of every pair; ``404`` when one is gone or another session's."""
    found: dict[str, FileRecord] = {}
    for file_id in dict.fromkeys(pair.file_id for pair in pairs):
        source = await files.get_file(redis, file_id, owner=owner, now=now)
        if source is None:
            raise NotFoundHttpError("File")
        found[file_id] = source
    return found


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
        namespace="batch:",
    )


async def _create(redis: Redis, body: BatchIn, *, owner: str) -> BatchRecord:
    pairs = _unique(_pairs(body))
    if len(pairs) > settings.max_batch_items:
        raise BatchTooLargeHttpError
    now = now_ms()
    sources = await _sources(redis, pairs, owner=owner, now=now)
    if sum(source.size for source in sources.values()) > settings.batch_bytes_limit:
        raise BatchTooLargeHttpError
    batch = BatchRecord(id=new_id(), owner=owner, status=BatchStatus.IN_PROGRESS, created_at=now)
    capable = await workers.worker_converters(redis)
    items: list[ConversionRecord] = []
    order: list[str] = []
    for pair in pairs:
        planned = await _plan(
            redis, pair, sources[pair.file_id], owner=owner, now=now, capable=capable
        )
        record = planned.record
        if not planned.reused:
            record = record.model_copy(update={"stage": ProgressStage.HELD, "batch": batch.id})
            items.append(record)
        order.append(record.id)
    outcome = await repository.create_batch(
        redis,
        batch,
        items,
        list(dict.fromkeys(order)),
        now=now,
        limit=settings.max_active_conversions,
    )
    if outcome is repository.CreateBatchOutcome.SOURCE_GONE:
        raise NotFoundHttpError("File")
    return batch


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
    """The batch's counts (from every item) and the page of items from `start`.

    Pages keep submit order; an item whose hash is gone is counted (as failed) but not listed.
    """
    loaded = await repository.load_items(redis, batch.id)
    total = len(loaded)
    entries = [
        (Cursor(score=total - i, id=item_id), record)
        for i, (item_id, record) in enumerate(loaded)
        if record is not None
    ]
    window = window_of(entries, start=start, limit=limit)
    return BatchView(summary=summarize([record for _, record in loaded]), window=window)


async def summary_of(redis: Redis, batch: BatchRecord) -> BatchSummary:
    """The batch's counts: the published ones once it is final, else computed from its items."""
    if batch.status.finished and batch.summary is not None:
        return batch.summary
    return summarize([record for _, record in await repository.load_items(redis, batch.id)])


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
    results: list[FileRecord] = []
    for _, record in await repository.load_items(redis, batch.id):
        if record is None or record.status is not ConversionStatus.SUCCEEDED:
            continue
        if record.result_file is None:
            continue
        result = await files.get_file(redis, record.result_file, owner=batch.owner, now=now)
        if result is not None:
            results.append(result)
    if not results:
        raise NotFoundHttpError("Archive")
    names = unique_names(result.name for result in results)
    return [
        Entry(name=name, sha256=result.sha256, size=result.size, file_id=result.id)
        for name, result in zip(names, results, strict=True)
    ]


async def cancel(
    redis: Redis, batch_id: str, session: Session | None
) -> tuple[BatchRecord, BatchSummary, bool]:
    """Cancel every unfinished item of the session's batch; succeeded results are kept.

    Held and queued items are cancelled at once (`CANCEL`, as `DELETE /conversions/{id}`); a
    running one gets a cancel request its worker acts on. Returns the batch, its counts, and
    whether an item is still running. The scheduler sets the final status on its next tick.
    """
    batch = await owned_batch(redis, batch_id, session)
    await redis.hset(keys.batch(batch.id), "cancel", 1)
    now = now_ms()
    for _, record in await repository.load_items(redis, batch.id):
        if record is not None and not record.status.finished:
            await conversions_repository.cancel_conversion(redis, record, now=now)
    await redis.delete(keys.batch_held(batch.id))
    loaded = [record for _, record in await repository.load_items(redis, batch.id)]
    running = any(r is not None and r.status is ConversionStatus.IN_PROGRESS for r in loaded)
    return batch, summarize(loaded), running
