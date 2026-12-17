"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's indexes.

Storing a batch is core's `convertly_core.infra.store`: `store_batch` (a file batch with its
items) and `store_unpacking` (a zip batch ``unpacking``; the unpacking worker then stores its
items with `store_unpacked`), and so is ending an unpacking one (`end_unpacking`). Cancelling a batch is one script (``cancel_batch.lua``).
Counts are never stored as counters: they are computed from the items
(`convertly_core.infra.batches`).
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys, reads
from convertly_core.infra.scripts import (
    CANCEL_FN,
    EMIT_FN,
    KEEP_LISTED_FN,
    cancel_args,
    finished_expiry,
    load_lua,
    session_ttl_ms,
)

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.records import BatchRecord, ConversionRecord

_CANCEL_BATCH: Final = (
    EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua("convertly_api.batches", "cancel_batch.lua")
)


async def cancel_batch(
    redis: Redis, batch: BatchRecord, items: list[ConversionRecord], *, now: int
) -> int:
    """Cancel the batch's unfinished `items` and drop its held list at once; how many still run."""
    script_keys = [keys.batch_held(batch.id)]
    for item in items:
        script_keys += cancel_args(item, now=now)[0]
    argv = [str(now), str(finished_expiry(now)), session_ttl_ms(), *(item.id for item in items)]
    return int(await redis.eval(_CANCEL_BATCH, len(script_keys), *script_keys, *argv))


async def get_batch(redis: Redis, batch_id: str, *, owner: str) -> BatchRecord | None:
    """The owner's batch, or None (also for another session's, or a malformed one)."""
    record = await reads.load_batch(redis, batch_id)
    return record if record is not None and record.owner == owner else None


async def item_ids(redis: Redis, batch_id: str) -> list[str]:
    """Every item id of the batch, in submit order."""
    return [str(item_id) for item_id in await redis.lrange(keys.batch_items(batch_id), 0, -1)]


async def load_items(redis: Redis, batch_id: str) -> list[ConversionRecord | None]:
    """Every item of the batch in submit order, with None for one whose hash is gone."""
    return await reads.load_conversions(redis, await item_ids(redis, batch_id))


async def load_batches(redis: Redis, batch_ids: list[str]) -> list[BatchRecord | None]:
    """The batches with these ids, in order; None for one whose hash is gone or malformed."""
    return await reads.load_batches(redis, batch_ids)
