"""Submitting batches and reading them back. A batch is a thin index over ordinary conversions.

Pairs are planned by the CLI's batch rules (`convertly_core.engine.batch.plan_pairs`): options
apply where they fit (a converter that lacks one, or rejects its value, leaves it out), a
same-format or unsupported pair is skipped rather than refusing the batch, and only a value
every converter rejects, or an option none has, refuses it. Nothing is stored before every pair
is planned. Items over the session's free active slots are created ``held``; the scheduler
releases them as slots free up.
"""

import json
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from taskiq.exceptions import SendTaskError

from convertly_api.batches import repository
from convertly_api.batches.archive import Entry
from convertly_api.common.errors import (
    ApiError,
    BatchNotFinishedHttpError,
    BatchTooLargeHttpError,
    ErrorOut,
    ErrorTargetOut,
    InvalidFieldHttpError,
    ItemHttpError,
    NotFoundHttpError,
    ServiceUnavailableHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.handlers import core_errors_out
from convertly_api.common.ids import new_id
from convertly_api.common.jobs import kick_unpack
from convertly_api.common.pagination import Cursor, PageStart, Window, walk_index, window_of
from convertly_api.conversions import repository as conversions_repository
from convertly_api.conversions import service as conversions
from convertly_api.files import repository as files
from convertly_api.system import repository as workers
from convertly_core import ConvertlyError, InvalidOptionsError
from convertly_core.engine.batch import PairPlan, number_clashes, plan_pairs
from convertly_core.engine.jobs import UnpackJob
from convertly_core.framework.catalog import sources_for
from convertly_core.infra import keys
from convertly_core.infra.batches import summarize
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    SkippedPair,
    StoredError,
    now_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pydantic import JsonValue
    from redis.asyncio import Redis
    from taskiq_redis import RedisStreamBroker

    from convertly_api.batches.schemas import BatchIn
    from convertly_api.sessions.service import Session
    from convertly_api.system.repository import Capabilities
    from convertly_core.infra.records import FileRecord

logger = logging.getLogger(__name__)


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
        own = item.options is not None
        options = item.options if item.options is not None else defaults
        where = f"items[{i}]" if own else ""
        pairs += [_Pair(f"items[{i}]", item.file_id, target, options, where) for target in targets]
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


def _fit(pairs: list[_Pair], sources: dict[str, FileRecord]) -> list[PairPlan]:
    """Plan every pair by the CLI's batch rules, each group of pairs sharing options together.

    Raises:
        ItemHttpError: An option no converter has, or a value every one rejects; named under
            ``items[i]`` when the options are that item's own.
    """
    groups: dict[str, list[int]] = {}
    for index, pair in enumerate(pairs):
        groups.setdefault(json.dumps(pair.options, sort_keys=True), []).append(index)
    planned: dict[int, PairPlan] = {}
    for indexes in groups.values():
        first = pairs[indexes[0]]
        formats = [(sources[pairs[i].file_id].format, pairs[i].target) for i in indexes]
        try:
            # Workers, not the API image, have the tools: `choose_queue` asks them who can run it.
            plans = plan_pairs(formats, first.options, check_requirements=False)
        except InvalidOptionsError as exc:
            status, errors = core_errors_out(exc)
            named = _prefixed(errors, first.options_path) if first.options_path else errors
            raise ItemHttpError(status, named) from None
        planned.update(zip(indexes, plans, strict=True))
    return [planned[i] for i in range(len(pairs))]


def _skipped(pair: _Pair, plan: PairPlan) -> SkippedPair:
    code, message = ("", "") if plan.outcome is None else (plan.outcome.code, plan.outcome.message)
    return SkippedPair(file_id=pair.file_id, target=plan.target, code=code, message=message)


async def create(
    redis: Redis,
    body: BatchIn,
    *,
    owner: str,
    idempotency_key: str | None = None,
    broker: RedisStreamBroker | None = None,
) -> BatchRecord:
    """Validate every item, store the batch and its items, and release what fits."""

    async def _create_fn() -> BatchRecord:
        if body.archive_file_id is not None:
            return await _create_from_zip(redis, body, owner=owner, broker=broker)
        return await _create(redis, body, owner=owner)

    return await conversions.idempotent(
        redis,
        owner,
        idempotency_key,
        body,
        create=_create_fn,
        load=lambda batch_id: repository.get_batch(redis, batch_id, owner=owner),
        ident=lambda record: record.id,
        namespace="batch:",
    )


async def _create_from_zip(
    redis: Redis, body: BatchIn, *, owner: str, broker: RedisStreamBroker | None
) -> BatchRecord:
    """Validate the archive, store the batch as ``unpacking``, pin the zip and kick the worker.

    Raises:
        NotFoundHttpError: The file is gone or belongs to another session.
        InvalidFieldHttpError: The file is not a zip.
        UnsupportedHttpError: A target has no sources at all in the catalog.
        ServiceUnavailableHttpError: The unpack task could not be kicked.
    """
    archive_id = body.archive_file_id
    if archive_id is None:
        raise NotFoundHttpError("File")  # unreachable: caller checked; guard for type narrowing
    if broker is None:
        raise ServiceUnavailableHttpError("No unpack broker is available.")
    now = now_ms()
    archive = await files.get_file(redis, archive_id, owner=owner, now=now)
    if archive is None:
        raise NotFoundHttpError("File")
    if archive.format != "zip":
        raise InvalidFieldHttpError(
            "The file is not a zip archive.",
            target=ErrorTargetOut(type="field", name="archive_file_id"),
        )
    targets = body.targets or []
    for i, target in enumerate(targets):
        if not sources_for(target):
            raise UnsupportedHttpError(
                f"No format converts to {target!r}.",
                target=ErrorTargetOut(type="field", name=f"targets[{i}]"),
            )
    batch = BatchRecord(
        id=new_id(),
        owner=owner,
        status=BatchStatus.UNPACKING,
        created_at=now,
        source_archive=archive_id,
        targets=targets,
        options=dict(body.options or {}),
    )
    stored = await repository.create_unpacking_batch(redis, batch, archive, now=now)
    if not stored:
        raise NotFoundHttpError("File")
    job = UnpackJob(batch_id=batch.id, request_id=request_id.get())
    if broker is None:  # pragma: no cover - checked above; guard for type narrowing
        raise ServiceUnavailableHttpError("No unpack broker is available.")
    try:
        await kick_unpack(broker, job)
    except SendTaskError:
        logger.exception("Failed to kick unpack job for batch %s", batch.id)
        # Roll back: mark the batch failed and release the zip pin.
        await repository.end_unpack(
            redis,
            batch,
            BatchStatus.FAILED,
            StoredError(code="service_unavailable", message="The unpack task could not be queued."),
            now=now_ms(),
        )
        raise ServiceUnavailableHttpError("The unpack task could not be queued.") from None
    return batch


async def _create(redis: Redis, body: BatchIn, *, owner: str) -> BatchRecord:
    pairs = _unique(_pairs(body))
    if len(pairs) > settings.max_batch_items:
        raise BatchTooLargeHttpError
    now = now_ms()
    sources = await _sources(redis, pairs, owner=owner, now=now)
    if sum(source.size for source in sources.values()) > settings.batch_bytes_limit:
        raise BatchTooLargeHttpError
    plans = _fit(pairs, sources)
    todo = [(pair, plan) for pair, plan in zip(pairs, plans, strict=True) if plan.outcome is None]
    skipped = [_skipped(p, plan) for p, plan in zip(pairs, plans, strict=True) if plan.outcome]
    if not todo:
        raise UnsupportedHttpError(
            f"Nothing in this batch can be converted: {skipped[0]['message']}.",
            target=ErrorTargetOut(type="field", name="targets"),
        )
    batch = BatchRecord(
        id=new_id(),
        owner=owner,
        status=BatchStatus.IN_PROGRESS,
        created_at=now,
        skipped=skipped,
    )
    capable = await workers.worker_converters(redis)
    items: list[ConversionRecord] = []
    order: list[str] = []
    for pair, plan in todo:
        # The options as given, less those this converter leaves out: stored like a single
        # conversion's, so the reuse of earlier results works across both.
        kept = {k: v for k, v in pair.options.items() if k not in plan.dropped}
        fitted = _Pair(pair.path, pair.file_id, plan.target, kept)
        planned = await _plan(
            redis, fitted, sources[pair.file_id], owner=owner, now=now, capable=capable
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
    summary = summarize([record for _, record in loaded], skipped=len(batch.skipped))
    return BatchView(summary=summary, window=window)


async def summary_of(redis: Redis, batch: BatchRecord) -> BatchSummary:
    """The batch's counts: the published ones once it is final, else computed from its items."""
    if batch.status.finished and batch.summary is not None:
        return batch.summary
    loaded = await repository.load_items(redis, batch.id)
    return summarize([record for _, record in loaded], skipped=len(batch.skipped))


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
    names = number_clashes([result.name for result in results])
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

    A batch still ``unpacking`` ends ``cancelled`` at once (the worker releases what it extracts
    later). Of a zip batch, the extracted files nothing pins any more are released; a pinned one
    is left to the expiry sweep.
    """
    batch = await owned_batch(redis, batch_id, session)
    await redis.hset(keys.batch(batch.id), "cancel", 1)
    now = now_ms()
    if batch.status is BatchStatus.UNPACKING:
        await repository.end_unpack(redis, batch, BatchStatus.CANCELLED, None, now=now)
        batch = await owned_batch(redis, batch_id, session)
    for _, record in await repository.load_items(redis, batch.id):
        if record is not None and not record.status.finished:
            await conversions_repository.cancel_conversion(redis, record, now=now)
    await redis.delete(keys.batch_held(batch.id))
    if batch.source_archive is not None:
        await repository.release_extracted(redis, batch, now=now)
    loaded = [record for _, record in await repository.load_items(redis, batch.id)]
    running = any(r is not None and r.status is ConversionStatus.IN_PROGRESS for r in loaded)
    return batch, summarize(loaded, skipped=len(batch.skipped)), running
