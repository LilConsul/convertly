"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's index.

Creating a batch stores every item, pins every source and releases what fits under the
active-conversions limit in one Lua script, so Redis applies it all at once. Counts are never
stored as counters: they are computed from the items (`convertly_core.infra.batches`).
"""

import json
from typing import TYPE_CHECKING

from convertly_api.conversions import repository as conversions
from convertly_api.files import repository as files
from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import BatchRecord, BatchStatus, RecordError, StoredError
from convertly_core.infra.scripts import (
    CREATE_BATCH,
    END_UNPACK,
    RELEASE_FILE,
    CreateBatchOutcome,
    create_batch_args,
    end_unpack_args,
    load_lua,
    release_file_args,
)

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.records import ConversionRecord, FileRecord

_CREATE_UNPACKING: str = load_lua("convertly_api.batches", "create_unpacking.lua")


async def create_unpacking_batch(
    redis: Redis, batch: BatchRecord, archive: FileRecord, *, now: int
) -> bool:
    """Store `batch` as ``unpacking``, pin the zip and register in the owner's index.

    Returns:
        False when the zip is gone, expired or another session's; True on success.
    """
    script_keys = [
        keys.batch(batch.id),
        keys.file_pins(archive.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(batch.owner),
        keys.file(archive.id),
    ]
    argv = [
        batch.owner,
        str(now),
        json.dumps(batch.to_hash()),
        batch.id,
    ]
    result = await redis.eval(_CREATE_UNPACKING, len(script_keys), *script_keys, *argv)
    return bool(result)


async def end_unpack(
    redis: Redis,
    batch: BatchRecord,
    status: BatchStatus,
    error: StoredError | None,
    *,
    now: int,
) -> bool:
    """Mark `batch` as `status` (``failed`` or ``cancelled``), releasing the zip pin.

    Returns the Lua result (non-zero on success).
    """
    script_keys, argv = end_unpack_args(batch, status, error, now=now)
    result = await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv)
    return bool(result)


async def release_extracted(redis: Redis, batch: BatchRecord, *, now: int) -> None:
    """Release the uploads the worker extracted from `batch`'s zip, as far as nothing pins them.

    A file a running item still pins (``-1``) stays for the expiry sweep; one already gone or not
    the batch owner's is skipped.
    """
    ids = [entry_file_id(batch.id, i) for i in range(batch.extracted)]
    for record in await files.load_files(redis, ids):
        if record is None:
            continue
        script_keys, argv = release_file_args(
            record.id, owner=batch.owner, sha256=record.sha256, now=now
        )
        await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)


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
