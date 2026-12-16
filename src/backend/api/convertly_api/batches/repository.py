"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's index.

Creating a batch stores every item, pins every source and releases what fits under the
active-conversions limit in one Lua script, so Redis applies it all at once. Counts are never
stored as counters: they are computed from the items (`convertly_core.infra.batches`).
"""

from typing import TYPE_CHECKING

from convertly_api.conversions import repository as conversions
from convertly_core.infra import keys
from convertly_core.infra.records import BatchRecord, RecordError
from convertly_core.infra.scripts import CREATE_BATCH, CreateBatchOutcome, create_batch_args

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.records import ConversionRecord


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
    members = sorted(str(m) for m in await redis.smembers(keys.convs_active(batch.owner)))
    script_keys, argv = create_batch_args(batch, items, order, members, now=now, limit=limit)
    outcome = await redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv)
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
