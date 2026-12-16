"""Planning conversion records: their queue, reuse key and stage. Shared by the API and worker.

`plan_item` plans one conversion, reusing an earlier result when it can; `plan_batch_items`
plans a batch's (file, target) pairs by the CLI's batch rules and each kept pair with
`plan_item`. Nothing is stored: the caller decides what an error means for its request.
"""

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from convertly_core import __version__
from convertly_core.engine.batch import Failed, Skipped, plan_pairs
from convertly_core.engine.conversion import validate_conversion
from convertly_core.errors import ConvertlyError, MissingToolError
from convertly_core.infra import keys
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    reuse_key,
)
from convertly_core.infra.store import load_conversion, load_file
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_core.engine.conversion import CheckedConversion
    from convertly_core.infra.records import FileRecord

SCAN_COUNT: Final = 1000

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


def choose_queue(checked: CheckedConversion, size: int, capable: Capabilities) -> str:
    """The queue to run on: one whose live workers have the converter, else one that may.

    The preferred queue is `slow` for a slow converter or an input of `slow_queue_min_size`
    bytes or more, else `fast`. A queue whose live workers list the converter wins, the
    preferred one first. Otherwise the job waits on a queue whose workers are unknown (none
    live, as while they restart, or an older worker that lists nothing), the preferred one
    first, so a deploy never turns a submit into an error.

    Raises:
        MissingToolError: Every queue has live workers that list their converters and none
            lists this one (the API answers ``501 missing_tool``).
    """
    slow = checked.queue == "slow" or size >= settings.slow_queue_min_size
    order = ("slow", "fast") if slow else ("fast", "slow")
    for queue in order:
        known = capable.get(queue)
        if known is not None and checked.converter in known:
            return queue
    for queue in order:
        if capable.get(queue) is None:
            return queue
    raise MissingToolError(f"No worker can run {checked.converter} right now.")


def build_item(  # noqa: PLR0913 - keyword-only: the context of the item
    source: FileRecord,
    checked: CheckedConversion,
    options: dict[str, JsonValue],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str | None = None,
) -> ConversionRecord:
    """The conversion of `source` to `checked.target`, ready to store; nothing is stored.

    It is ``HELD`` when it belongs to a `batch` (the scheduler releases it), else ``QUEUED``.

    Raises:
        MissingToolError: No worker can run the converter (see `choose_queue`).
    """
    return ConversionRecord(
        id=uuid.uuid4().hex,
        owner=owner,
        source_file=source.id,
        source_format=source.format,
        target=checked.target,
        converter=checked.converter,
        options=options,
        status=ConversionStatus.NOT_STARTED,
        stage=ProgressStage.QUEUED if batch is None else ProgressStage.HELD,
        queue=choose_queue(checked, source.size, capable),
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        request_id=request_id,
        reuse_key=reuse_key(
            sha256=source.sha256,
            target=checked.target,
            options=options,
            converter=checked.converter,
            version=__version__,
        ),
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
    checked: CheckedConversion,
    options: dict[str, JsonValue],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str | None = None,
) -> PlannedItem:
    """The conversion `checked` of `source`: an earlier one to reuse, else a new one.

    The earlier one is this owner's succeeded conversion of the same content, target, options
    and converter whose result is still there; a new one is `build_item`'s.

    Raises:
        MissingToolError: No worker can run the converter (see `choose_queue`).
    """
    key = reuse_key(
        sha256=source.sha256,
        target=checked.target,
        options=options,
        converter=checked.converter,
        version=__version__,
    )
    earlier = await _reusable(redis, owner, key, now=now)
    if earlier is not None:
        return PlannedItem(earlier, reused=True)
    record = build_item(
        source,
        checked,
        options,
        owner=owner,
        now=now,
        capable=capable,
        request_id=request_id,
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


@dataclass(frozen=True, slots=True)
class PairItem:
    """One (file, target) pair of a batch: its item, why it is skipped, or why it failed."""

    target: str
    outcome: PlannedItem | Skipped | Failed | ConvertlyError


async def plan_batch_items(  # noqa: PLR0913 - keyword-only: the context of the items
    redis: Redis,
    pairs: Sequence[tuple[FileRecord, str]],
    options: dict[str, JsonValue],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str,
) -> list[PairItem]:
    """Plan `pairs` sharing `options` (`plan_pairs`), then each kept pair with `plan_item`.

    A pair keeps the options its converter has (the others are dropped, as in the CLI), so
    its item is stored like a single conversion's and reuses its results. A same-format or
    unsupported pair is `Skipped`; a core error of one pair (a missing tool) is its outcome.
    Pairs come back in the given order, items ``HELD`` for `batch`.

    Raises:
        InvalidOptionsError: An option no converter has, or a value every one rejects.
        UnsupportedConversionError: A target is not a known format.
    """
    plans = plan_pairs([(s.format, t) for s, t in pairs], options, check_requirements=False)
    planned: list[PairItem] = []
    for (source, _), plan in zip(pairs, plans, strict=True):
        if plan.outcome is not None:
            planned.append(PairItem(plan.target, plan.outcome))
            continue
        kept = {k: v for k, v in options.items() if k not in plan.dropped}
        try:
            checked = validate_conversion(
                source.format, plan.target, kept, check_requirements=False
            )
            outcome: PlannedItem | ConvertlyError = await plan_item(
                redis,
                source,
                checked,
                kept,
                owner=owner,
                now=now,
                capable=capable,
                request_id=request_id,
                batch=batch,
            )
        except ConvertlyError as exc:
            outcome = exc
        planned.append(PairItem(plan.target, outcome))
    return planned
