"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's index.

Creating a batch stores every item, pins every source and releases what fits under the
active-conversions limit in one Lua script, so Redis applies it all at once. Counts are never
stored as counters: they are computed from the items (`convertly_core.infra.batches`).
"""

import json
from enum import IntEnum
from typing import TYPE_CHECKING, Final

from convertly_api.conversions import repository as conversions
from convertly_core.infra import keys
from convertly_core.infra.records import BatchRecord, RecordError
from convertly_core.infra.scripts import (
    EMIT_FN,
    JOIN_ROTATION_FN,
    RELEASE_HELD_FN,
    load_lua,
    session_ttl_ms,
)

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.records import ConversionRecord

_CREATE_BATCH: Final = (
    JOIN_ROTATION_FN
    + EMIT_FN
    + RELEASE_HELD_FN
    + load_lua("convertly_api.batches", "create_batch.lua")
)


class CreateBatchOutcome(IntEnum):
    """What `create_batch` did; the values are the codes ``create_batch.lua`` returns."""

    CREATED = 1
    SOURCE_GONE = 0


async def create_batch(  # noqa: PLR0913 - keyword-only: the clock and the limit
    redis: Redis,
    batch: BatchRecord,
    items: list[ConversionRecord],
    order: list[str],
    *,
    now: int,
    limit: int,
) -> CreateBatchOutcome:
    """Store `batch` and its new `items` (stage ``held``), then release what fits.

    `order` is every item id in submit order, reused conversions included.
    """
    sources = list(dict.fromkeys(item.source_file for item in items))
    index = {source: i for i, source in enumerate(sources, start=1)}
    members = sorted(str(m) for m in await redis.smembers(keys.convs_active(batch.owner)))
    candidates = items[:limit]
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(batch.owner),
        keys.convs_owner(batch.owner),
        keys.convs_active(batch.owner),
        keys.session_events(batch.owner),
    ]
    for source in sources:
        script_keys += [keys.file(source), keys.file_pins(source)]
    for item in items:
        script_keys += [keys.conv(item.id), keys.conv_events(item.id)]
    script_keys += [keys.conv(member) for member in members]
    for item in candidates:
        script_keys += [
            keys.conv(item.id),
            keys.conv_events(item.id),
            keys.pending(item.queue, batch.owner),
            keys.pending_sessions(item.queue),
        ]
    expires_at = max((item.expires_at for item in items), default=now)
    argv = [
        batch.owner,
        str(now),
        session_ttl_ms(),
        str(limit),
        json.dumps({"id": batch.id, "hash": batch.to_hash()}),
        str(expires_at),
        str(len(sources)),
        str(len(items)),
        str(len(members)),
        str(len(candidates)),
        json.dumps(order),
        *sources,
        *(
            json.dumps({"id": i.id, "hash": i.to_hash(), "source": index[i.source_file]})
            for i in items
        ),
        *members,
        *(item.id for item in candidates),
    ]
    outcome = await redis.eval(_CREATE_BATCH, len(script_keys), *script_keys, *argv)
    return CreateBatchOutcome(int(outcome))


async def get_batch(redis: Redis, batch_id: str, *, owner: str) -> BatchRecord | None:
    """The owner's batch, or None (also for another session's, or a malformed one)."""
    fields = await redis.hgetall(keys.batch(batch_id))
    if not fields:
        return None
    try:
        record = BatchRecord.from_hash(batch_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        return None
    return record if record.owner == owner else None


async def item_ids(redis: Redis, batch_id: str) -> list[str]:
    """Every item id of the batch, in submit order."""
    return [str(i) for i in await redis.lrange(keys.batch_items(batch_id), 0, -1)]


async def load_items(redis: Redis, batch_id: str) -> list[tuple[str, ConversionRecord | None]]:
    """Every item of the batch in submit order, with None for one whose hash is gone."""
    ids = await item_ids(redis, batch_id)
    return list(zip(ids, await conversions.load_conversions(redis, ids), strict=True))


async def load_batches(redis: Redis, batch_ids: list[str]) -> list[BatchRecord | None]:
    """The batches with these ids, in order; None for one whose hash is gone or malformed."""
    async with redis.pipeline(transaction=False) as pipe:
        for batch_id in batch_ids:
            pipe.hgetall(keys.batch(batch_id))
        rows = await pipe.execute()
    found: list[BatchRecord | None] = []
    for batch_id, row in zip(batch_ids, rows, strict=True):
        try:
            found.append(
                BatchRecord.from_hash(batch_id, {str(k): str(v) for k, v in row.items()})
                if row
                else None
            )
        except RecordError:
            found.append(None)
    return found
