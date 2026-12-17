"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's indexes.

Creating a batch stores every item, pins every source and releases what fits under the
active-conversions limit in one Lua script, so Redis applies it all at once; cancelling one is
one script too. Counts are never stored as counters: they are computed from the items
(`convertly_core.infra.batches`).
"""

import json
from enum import IntEnum
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.reads import load_conversions
from convertly_core.infra.records import BatchRecord, RecordError
from convertly_core.infra.scripts import (
    CANCEL_FN,
    EMIT_FN,
    KEEP_LISTED_FN,
    RELEASE_HELD_FN,
    cancel_args,
    finished_expiry,
    load_lua,
    release_held_args,
    session_ttl_ms,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis

    from convertly_core.infra.records import ConversionRecord

_CREATE_BATCH: Final = (
    RELEASE_HELD_FN + KEEP_LISTED_FN + load_lua("convertly_api.batches", "create_batch.lua")
)

_CANCEL_BATCH: Final = (
    EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua("convertly_api.batches", "cancel_batch.lua")
)


class CreateBatchOutcome(IntEnum):
    """What `create_batch` did; the values are the codes ``create_batch.lua`` returns."""

    CREATED = 1
    SOURCE_GONE = 0
    TOO_MANY_OPEN = -2


async def create_batch(  # noqa: PLR0913 - keyword-only: the clock and the limits
    redis: Redis,
    batch: BatchRecord,
    items: list[ConversionRecord],
    order: list[str],
    *,
    now: int,
    active_limit: int,
    open_limit: int,
) -> CreateBatchOutcome:
    """Store `batch` and its new `items` (stage ``held``), then release what fits.

    `order` is every item id in submit order, reused conversions included. Refused when the
    owner already has `open_limit` unfinished batches.
    """
    owner = batch.owner
    sources = list(dict.fromkeys(item.source_file for item in items))
    source_index = {source: position for position, source in enumerate(sources, start=1)}
    open_batches = sorted(
        str(member) for member in await redis.smembers(keys.batches_open_owner(owner))
    )
    active = sorted(str(member) for member in await redis.smembers(keys.convs_active(owner)))
    release_keys, release_argv = release_held_args(
        owner,
        batch.id,
        [item.id for item in items[:active_limit]],
        {item.id: item for item in items},
        active,
        limit=active_limit,
        now=now,
    )
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(owner),
        keys.convs_owner(owner),
        keys.session_events(owner),
        keys.batches_open_owner(owner),
    ]
    for source in sources:
        script_keys += [keys.file(source), keys.file_pins(source)]
    for item in items:
        script_keys += [keys.conv(item.id), keys.conv_events(item.id)]
    script_keys += [keys.batch(open_id) for open_id in open_batches]
    script_keys += release_keys
    argv = [
        owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        json.dumps({"id": batch.id, "hash": batch.to_hash()}),
        str(max((item.expires_at for item in items), default=now)),
        str(len(sources)),
        str(len(items)),
        str(len(open_batches)),
        json.dumps(order),
        *(
            json.dumps(
                {"id": item.id, "hash": item.to_hash(), "source": source_index[item.source_file]}
            )
            for item in items
        ),
        *open_batches,
        *release_argv,
    ]
    outcome = await redis.eval(_CREATE_BATCH, len(script_keys), *script_keys, *argv)
    return CreateBatchOutcome(int(outcome))


async def cancel_batch(
    redis: Redis, batch: BatchRecord, items: list[ConversionRecord], *, now: int
) -> int:
    """Cancel the batch's unfinished `items` and drop its held list at once; how many still run."""
    script_keys = [keys.batch_held(batch.id)]
    for item in items:
        script_keys += cancel_args(item, now=now)[0]
    argv = [str(now), str(finished_expiry(now)), session_ttl_ms(), *(item.id for item in items)]
    return int(await redis.eval(_CANCEL_BATCH, len(script_keys), *script_keys, *argv))


def _decoded(batch_id: str, row: Mapping[bytes | str, bytes | str]) -> BatchRecord | None:
    if not row:
        return None
    try:
        return BatchRecord.from_hash(
            batch_id, {str(field): str(value) for field, value in row.items()}
        )
    except RecordError:
        return None


async def get_batch(redis: Redis, batch_id: str, *, owner: str) -> BatchRecord | None:
    """The owner's batch, or None (also for another session's, or a malformed one)."""
    record = _decoded(batch_id, await redis.hgetall(keys.batch(batch_id)))
    return record if record is not None and record.owner == owner else None


async def item_ids(redis: Redis, batch_id: str) -> list[str]:
    """Every item id of the batch, in submit order."""
    return [str(item_id) for item_id in await redis.lrange(keys.batch_items(batch_id), 0, -1)]


async def load_items(redis: Redis, batch_id: str) -> list[ConversionRecord | None]:
    """Every item of the batch in submit order, with None for one whose hash is gone."""
    return await load_conversions(redis, await item_ids(redis, batch_id))


async def load_batches(redis: Redis, batch_ids: list[str]) -> list[BatchRecord | None]:
    """The batches with these ids, in order; None for one whose hash is gone or malformed."""
    async with redis.pipeline(transaction=False) as pipe:
        for batch_id in batch_ids:
            pipe.hgetall(keys.batch(batch_id))
        rows = await pipe.execute()
    return [_decoded(batch_id, row) for batch_id, row in zip(batch_ids, rows, strict=True)]
