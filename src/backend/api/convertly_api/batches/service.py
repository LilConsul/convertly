"""Submitting batches and reading them back. A batch is a thin index over ordinary conversions.

Pairs are planned by the CLI's batch rules (`convertly_core.engine.batch.plan_pairs`): options
apply where they fit (a converter that lacks one, or rejects its value, leaves it out), a
same-format or unsupported pair is skipped and a pair no worker can run fails on its own rather
than refusing the batch, and only a value every converter rejects, or an option none has,
refuses it. Each pair is validated once, by `plan_pairs`, then becomes an item with
`convertly_core.infra.items.plan_batch_items`, which the worker's unpack task uses too. Pairs that
become the same conversion once fitted are one item. Nothing is stored before every pair is
planned. Items over the session's free active slots are created ``held``; the scheduler releases
them as slots free up.

A zip batch (`archive_file_id`) is stored ``unpacking`` with its zip pinned; the scheduler queues
its unpack task, and the worker plans the entries the same way.
"""

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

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
from convertly_core import InvalidOptionsError
from convertly_core.engine.batch import PairPlan, number_clashes, plan_pairs
from convertly_core.formats.archive import Zip
from convertly_core.framework.catalog import sources_for
from convertly_core.infra import keys
from convertly_core.infra.batches import summarize_batch
from convertly_core.infra.items import options_key, plan_batch_items, worker_converters
from convertly_core.infra.job_secrets import seal_options
from convertly_core.infra.logs import request_id
from convertly_core.infra.reads import load_conversions
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    SkippedPair,
    now_ms,
)
from convertly_core.infra.scripts import CreateBatchOutcome
from convertly_core.infra.store import (
    end_unpacking,
    release_extracted,
    store_batch,
    store_unpacking,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_api.batches.schemas import BatchIn
    from convertly_api.sessions.service import Session
    from convertly_core.engine.batch import SkippedPairPlan
    from convertly_core.infra.records import FailedPair, FileRecord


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


def _pair_groups(pairs: list[_Pair]) -> list[list[_Pair]]:
    """Group identical pairs while retaining the paths of every submitted option."""
    groups: dict[tuple[str, str, str], list[_Pair]] = {}
    for pair in pairs:
        key = (pair.file_id, pair.target, options_key(pair.options))
        groups.setdefault(key, []).append(pair)
    return list(groups.values())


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


def _fit(
    pairs: list[_Pair], sources: dict[str, FileRecord]
) -> list[tuple[FileRecord, PairPlan[JsonValue] | SkippedPairPlan]]:
    """Plan every pair by the CLI's batch rules, each group of pairs sharing options together.

    Raises:
        ItemHttpError: An option no converter has, or a value every one rejects; named under
            ``items[i]`` when the options are that item's own.
    """
    groups: dict[str, list[int]] = {}
    for index, pair in enumerate(pairs):
        groups.setdefault(options_key(pair.options), []).append(index)
    planned: dict[int, PairPlan[JsonValue] | SkippedPairPlan] = {}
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
    return [(sources[pair.file_id], planned[index]) for index, pair in enumerate(pairs)]


async def create(
    redis: Redis, body: BatchIn, *, owner: str, idempotency_key: str | None = None
) -> BatchRecord:
    """Validate every item, store the batch and its items, and release what fits.

    With `archive_file_id`, store the batch ``unpacking`` instead; its items come later.
    """
    archive_id = body.archive_file_id
    # Defaults replaced by every item are unused and have no validated meaning.
    if body.items is not None and all(item.options is not None for item in body.items):
        body = body.model_copy(update={"options": None})
    load = partial(repository.get_batch, redis, owner=owner)
    submit: Callable[[], Awaitable[BatchRecord]]
    try:
        if archive_id is None:
            fitted, body = await _plan_files(redis, body, owner=owner)
            submit = partial(_store_files, redis, fitted, owner=owner)
        else:
            batch = await _plan_zip(redis, body, archive_id, owner=owner)
            submit = partial(_store_zip, redis, batch)
            if batch.sealed_secrets is not None:
                body = body.model_copy(update={"options": batch.options})
    except NotFoundHttpError:
        original = await conversions.replay(
            redis, owner, idempotency_key, body, load=load, namespace="batch"
        )
        if original is None:
            raise
        return original
    return await conversions.idempotent(
        redis,
        owner,
        idempotency_key,
        body,
        create=submit,
        load=load,
        ident=lambda record: record.id,
        namespace="batch",
    )


async def _plan_zip(redis: Redis, body: BatchIn, archive_id: str, *, owner: str) -> BatchRecord:
    """Validate the archive and targets and prepare the unpacking record.

    Raises:
        NotFoundHttpError: The file is gone or belongs to another session.
        InvalidFieldHttpError: The file is not a zip.
        UnsupportedHttpError: A target has no sources at all in the catalog.
        InvalidOptionsError: An option no converter to the targets has, or a value every one
            that has it rejects (answered ``400 invalid_options``).
    """
    now = now_ms()
    archive = await files.get_file(redis, archive_id, owner=owner, now=now)
    if archive is None:
        raise NotFoundHttpError("File")
    if archive.format != Zip.name:
        raise InvalidFieldHttpError(
            "The file is not a zip archive.",
            target=ErrorTargetOut(type="field", name="archive_file_id"),
        )
    targets = body.targets or []
    for index, target in enumerate(targets):
        if not sources_for(target):
            raise UnsupportedHttpError(
                f"No format converts to {target!r}.",
                target=ErrorTargetOut(type="field", name=f"targets[{index}]"),
            )
    options = body.options or {}
    # The zip may hold any source of the targets: its options are checked against all of them,
    # by the file batch's rules, so an option nothing can use is refused now, not after unpacking.
    pairs = [(source.format, target) for target in targets for source in sources_for(target)]
    plans = plan_pairs(pairs, options)
    secrets = {
        name: value
        for plan in plans
        if isinstance(plan, PairPlan)
        for name, value in plan.secrets.items()
    }
    batch_id = new_id()
    return BatchRecord(
        id=batch_id,
        owner=owner,
        status=BatchStatus.UNPACKING,
        created_at=now,
        source_archive=archive.id,
        targets=targets,
        options={name: value for name, value in options.items() if name not in secrets},
        sealed_secrets=seal_options(batch_id, secrets) if secrets else None,
        request_id=request_id.get(),
    )


async def _store_zip(redis: Redis, batch: BatchRecord) -> BatchRecord:
    outcome = await store_unpacking(redis, batch, now=now_ms())
    return _created(batch, outcome)


def _created(batch: BatchRecord, outcome: CreateBatchOutcome) -> BatchRecord:
    """`batch` once stored, else the error its outcome means."""
    match outcome:
        case CreateBatchOutcome.CREATED:
            return batch
        case CreateBatchOutcome.TOO_MANY_OPEN:
            raise OpenBatchesLimitHttpError
        case _:
            raise NotFoundHttpError("File")


def _nothing_to_run(skipped: list[SkippedPair], failed: list[FailedPair]) -> ApiError:
    """Why a batch none of whose pairs can run is refused: no worker for any, else unsupported."""
    if failed:
        return MissingToolHttpError(failed[0]["converter"])
    return UnsupportedHttpError(
        f"Nothing in this batch can be converted: {skipped[0]['message']}.",
        target=ErrorTargetOut(type="field", name="targets"),
    )


async def _plan_files(
    redis: Redis, body: BatchIn, *, owner: str
) -> tuple[list[tuple[FileRecord, PairPlan[JsonValue] | SkippedPairPlan]], BatchIn]:
    groups = _pair_groups(_pairs(body))
    if len(groups) > settings.max_batch_items:
        raise BatchTooLargeHttpError
    now = now_ms()
    pairs = [group[0] for group in groups]
    sources = await _sources(redis, pairs, owner=owner, now=now)
    if sum(source.size for source in sources.values()) > settings.batch_bytes_limit:
        raise BatchTooLargeHttpError
    fitted = _fit(pairs, sources)
    excluded: dict[str, set[str]] = {}
    for group, (_, plan) in zip(groups, fitted, strict=True):
        if isinstance(plan, PairPlan) and plan.secrets:
            for pair in group:
                excluded.setdefault(pair.options_path, set()).update(plan.secrets)
    return fitted, _public_request(body, excluded)


def _public_request(body: BatchIn, excluded: dict[str, set[str]]) -> BatchIn:
    """Remove validated credentials from shared defaults and per-file overrides."""
    if not excluded:
        return body
    options = body.options
    if options is not None:
        options = {
            name: value for name, value in options.items() if name not in excluded.get("", ())
        }
    items = body.items
    if items is not None:
        items = [
            item.model_copy(
                update={
                    "options": {
                        name: value for name, value in item.options.items() if name not in names
                    }
                }
            )
            if item.options is not None and (names := excluded.get(f"items[{index}]")) is not None
            else item
            for index, item in enumerate(items)
        ]
    return body.model_copy(update={"options": options, "items": items})


async def _store_files(
    redis: Redis,
    fitted: list[tuple[FileRecord, PairPlan[JsonValue] | SkippedPairPlan]],
    *,
    owner: str,
) -> BatchRecord:
    now = now_ms()
    batch_id = new_id()
    items = await plan_batch_items(
        redis,
        fitted,
        owner=owner,
        now=now,
        capable=await worker_converters(redis),
        request_id=request_id.get(),
        batch=batch_id,
    )
    if not items.order:
        raise _nothing_to_run(items.skipped, items.failed)
    batch = BatchRecord(
        id=batch_id,
        owner=owner,
        status=BatchStatus.IN_PROGRESS,
        created_at=now,
        skipped=items.skipped,
        failed=items.failed,
    )
    outcome = await store_batch(redis, batch, items.new, items.order, now=now)
    return _created(batch, outcome)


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
    batch too new to have any is counted here (a zip batch still unpacking has no items yet).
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

    A batch still ``unpacking`` ends ``cancelled`` at once with what it extracted released
    (`end_unpacking`; the worker then takes and stores nothing more), and nothing else is done.
    Otherwise (also when the worker stored its items first) one script (``cancel_batch.lua``) drops
    the held list and cancels each item as ``DELETE /conversions/{id}`` does: held and queued
    ones at once, a running one gets a cancel request its worker acts on. Of a zip batch, the
    extracted files nothing pins any more are released; a pinned one is left to the expiry
    sweep. Returns the batch, its counts, and whether an item is still running. The scheduler
    sets the final status once nothing is left unfinished.
    """
    batch = await owned_batch(redis, batch_id, session)
    now = now_ms()
    if batch.status is BatchStatus.UNPACKING:
        ended = await end_unpacking(redis, batch, BatchStatus.CANCELLED, None, now=now)
        # Cancelled now (its files released, no items), or in progress when the worker stored
        # its items first.
        batch = await owned_batch(redis, batch_id, session)
        if ended:
            return batch, summarize_batch(batch, []), False
    unfinished = [
        item
        for item in await repository.load_items(redis, batch.id)
        if item is not None and not item.status.finished
    ]
    running = await repository.cancel_batch(redis, batch, unfinished, now=now)
    if batch.source_archive is not None:
        await release_extracted(redis, batch.id, now=now)
    summary = summarize_batch(batch, await repository.load_items(redis, batch.id))
    return batch, summary, running > 0
