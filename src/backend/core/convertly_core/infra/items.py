"""Planning conversion records: their queue, reuse key and stage. Shared by the API and worker.

`plan_item` plans one conversion, reusing an earlier result when it can, or says that no live
worker can run it; `plan_batch_items` turns a batch's pairs, fitted by the CLI's batch rules
(`plan_pairs`), into items with `plan_item`. Nothing is stored.
"""

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from convertly_core import __version__
from convertly_core.engine.batch import SkippedPairPlan
from convertly_core.infra import keys
from convertly_core.infra.job_secrets import seal_options
from convertly_core.infra.reads import load_conversion, load_file
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FailedPair,
    ProgressStage,
    SkippedPair,
    reuse_key,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue, SecretStr
    from redis.asyncio import Redis

    from convertly_core.engine.batch import PairPlan
    from convertly_core.framework.catalog import Availability
    from convertly_core.framework.converter import Converter
    from convertly_core.infra.records import FileRecord

SCAN_COUNT: Final = 1000
NO_WORKER_REASON: Final = "No running worker can do this conversion."

type Capabilities = dict[str, set[str] | None]
"""Queue -> the converters its live workers can run, or None when that is unknown.

A queue missing from the map has no live worker. None means a live worker on it publishes no
``converters`` (an older one during a rollout), so it may run anything.
"""


async def worker_converters(redis: Redis) -> Capabilities:
    """What the live workers of each queue can run (``worker:{id}.converters``).

    A worker without a readable field is unknown, not "capable of nothing": its queue becomes
    None, whatever its other workers publish. Redis errors propagate: the caller answers
    ``503``.
    """
    capable: Capabilities = {}
    # SCAN walks the whole keyspace; a large COUNT keeps this to a few round trips.
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        queue, raw = await redis.hmget(key, ["queue", "converters"])
        if queue is None:  # expired since SCAN
            continue
        listed = _converter_names(raw)
        known = capable.setdefault(str(queue), set())
        if listed is None or known is None:
            capable[str(queue)] = None
        else:
            known.update(listed)
    return capable


def availability(capable: Capabilities) -> Availability:
    """Which converters the live workers can run: None when one can, else `NO_WORKER_REASON`.

    A queue whose workers are unknown (an older worker without ``converters``) may run
    anything, so it makes every converter available.
    """
    unknown = any(known is None for known in capable.values())
    names = set().union(*(known for known in capable.values() if known is not None))

    def by_workers(cls: type[Converter]) -> str | None:
        return None if unknown or cls.name in names else NO_WORKER_REASON

    return by_workers


def _converter_names(raw: str | bytes | None) -> list[str] | None:
    """The names in a ``converters`` field; None when it is missing or unreadable."""
    if raw is None:
        return None
    try:
        listed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(listed, list):
        return None
    return [name for name in listed if isinstance(name, str)]


def choose_queue(item: PairPlan[JsonValue], size: int, capable: Capabilities) -> str | None:
    """The queue to run on: one whose live workers have the converter, else one that may.

    The preferred queue is `slow` for a slow converter or an input of `slow_queue_min_size`
    bytes or more, else `fast`. A queue whose live workers list the converter wins, the
    preferred one first. Otherwise the job waits on a queue whose workers are unknown (none
    live, as while they restart, or an older worker that lists nothing), the preferred one
    first, so a deploy never turns a submit into an error. None when every queue has live
    workers that list their converters and none lists this one.
    """
    slow = item.queue == "slow" or size >= settings.slow_queue_min_size
    order = ("slow", "fast") if slow else ("fast", "slow")
    for queue in order:
        known = capable.get(queue)
        if known is not None and item.converter in known:
            return queue
    for queue in order:
        if capable.get(queue) is None:
            return queue
    return None


def build_item(  # noqa: PLR0913 - keyword-only: the context of the item
    source: FileRecord,
    item: PairPlan[JsonValue],
    *,
    queue: str,
    owner: str,
    now: int,
    request_id: str | None,
    key: str | None,
    batch: str | None = None,
) -> ConversionRecord:
    """The conversion of `source` as `item` says, on `queue`, ready to store; nothing is stored.

    `key` is its `reuse_key`, which the caller computed to look for an earlier result. It is
    ``HELD`` when it belongs to a `batch` (the scheduler releases it, setting `queued_at`), else
    ``QUEUED`` since `now`.
    """
    conv_id = uuid.uuid4().hex
    return ConversionRecord(
        id=conv_id,
        owner=owner,
        source_file=source.id,
        source_format=source.format,
        target=item.target,
        converter=item.converter,
        options=item.options,
        sealed_secrets=seal_options(conv_id, item.secrets) if item.secrets else None,
        status=ConversionStatus.NOT_STARTED,
        stage=ProgressStage.QUEUED if batch is None else ProgressStage.HELD,
        queue=queue,
        created_at=now,
        queued_at=now if batch is None else None,
        expires_at=now + settings.file_ttl_seconds * 1000,
        request_id=request_id,
        reuse_key=key,
        batch=batch,
    )


def entry_file_id(batch_id: str, index: int) -> str:
    """The id of the file extracted from entry `index` of a batch's zip (32 hex characters).

    Derived, so a worker that starts again names the same files and the API can find them.
    """
    return uuid.uuid5(uuid.NAMESPACE_URL, f"convertly:{batch_id}:{index}").hex


@dataclass(frozen=True, slots=True)
class PlannedItem:
    """A conversion ready to store (`reused` False), or the earlier one to use instead."""

    record: ConversionRecord
    reused: bool


async def plan_item(  # noqa: PLR0913 - keyword-only: the context of the item
    redis: Redis,
    source: FileRecord,
    item: PairPlan[JsonValue],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str | None = None,
) -> PlannedItem | None:
    """Converting `source` as `item` says: an earlier conversion to reuse, else a new one.

    `item` is already validated (the API's check for a single conversion, `plan_pairs` for a
    batch's pairs); its public options are stored as given. A conversion with secrets skips reuse.
    A reusable result belongs to this owner and matches the content, target, options and converter.
    A new item runs on `choose_queue`'s queue. None
    when no live worker can run the converter (and nothing can be reused): the caller decides
    what that means.
    """
    key = None
    if not item.secrets:
        key = reuse_key(
            sha256=source.sha256,
            target=item.target,
            options=item.options,
            converter=item.converter,
            version=__version__,
        )
        earlier = await _reusable(redis, owner, key, now=now)
        if earlier is not None:
            return PlannedItem(earlier, reused=True)
    queue = choose_queue(item, source.size, capable)
    if queue is None:
        return None
    record = build_item(
        source,
        item,
        queue=queue,
        owner=owner,
        now=now,
        request_id=request_id,
        key=key,
        batch=batch,
    )
    return PlannedItem(record, reused=False)


async def _reusable(redis: Redis, owner: str, key: str, *, now: int) -> ConversionRecord | None:
    """The session's earlier succeeded conversion for `key`, if its result is still there."""
    conv_id = await redis.get(keys.reuse(owner, key))
    if conv_id is None:
        return None
    earlier = await load_conversion(redis, str(conv_id))
    if earlier is None or earlier.owner != owner or earlier.result_file is None:
        return None
    if earlier.status is not ConversionStatus.SUCCEEDED:
        return None
    result = await load_file(redis, earlier.result_file)
    if result is None or result.owner != owner or result.expired(now=now):
        return None
    return earlier


def options_key(options: dict[str, JsonValue]) -> str:
    """The options as one comparable string, so equal options in any order dedupe as one."""
    return json.dumps(options, sort_keys=True)


@dataclass(frozen=True, slots=True)
class BatchItems:
    """What a batch's fitted pairs became."""

    new: list[ConversionRecord]  # to store, stage held
    order: list[str]  # every item id in submit order, reused ones included, without repeats
    skipped: list[SkippedPair]  # pairs that need no conversion or have none
    failed: list[FailedPair]  # pairs no live worker can run (`missing_tool`)


async def plan_batch_items(  # noqa: PLR0913 - keyword-only: the context of the items
    redis: Redis,
    pairs: Sequence[tuple[FileRecord, PairPlan[JsonValue] | SkippedPairPlan]],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str,
) -> BatchItems:
    """Each (source, plan) pair, as `plan_pairs` fitted it, as an item of `batch` (`plan_item`).

    The pair is validated once, by `plan_pairs`: its converter and kept options are the item's,
    so its item is stored like a single conversion's and reuses its results. Pairs that are the
    same conversion once fitted (same file, target and kept options) are one item. A skipped
    pair (`same_format`, `unsupported`) is listed in `skipped`; a pair no worker can run fails
    on its own (`failed`), as a failed item does in the CLI, instead of refusing the batch.
    Items are ``HELD``.
    """
    planned = BatchItems(new=[], order=[], skipped=[], failed=[])
    seen: set[tuple[str, str, str, tuple[tuple[str, SecretStr], ...]]] = set()
    order: dict[str, None] = {}
    for source, plan in pairs:
        kept = {} if isinstance(plan, SkippedPairPlan) else plan.options
        secrets = () if isinstance(plan, SkippedPairPlan) else tuple(sorted(plan.secrets.items()))
        identity = (source.id, plan.target, options_key(kept), secrets)
        if identity in seen:
            continue
        seen.add(identity)
        if isinstance(plan, SkippedPairPlan):
            planned.skipped.append(
                SkippedPair(
                    file_id=source.id,
                    target=plan.target,
                    code=plan.skipped.code,
                    message=plan.skipped.message,
                )
            )
            continue
        item = await plan_item(
            redis,
            source,
            plan,
            owner=owner,
            now=now,
            capable=capable,
            request_id=request_id,
            batch=batch,
        )
        if item is None:
            planned.failed.append(
                FailedPair(file_id=source.id, target=plan.target, converter=plan.converter)
            )
            continue
        if not item.reused:
            planned.new.append(item.record)
        order[item.record.id] = None  # two pairs may reuse one earlier conversion
    planned.order.extend(order)
    return planned
