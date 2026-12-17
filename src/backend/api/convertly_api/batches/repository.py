"""Batch records in Redis: ``batch:{id}``, its item lists and the owner's indexes.

Creating a batch stores every item, pins every source and releases what fits under the
active-conversions limit in one Lua script (`CREATE_BATCH`, core, which the unpacking worker
runs too), so Redis applies it all at once; storing a zip batch ``unpacking``, ending one and
cancelling one are one script each. Counts are never stored as counters: they are computed from
the items (`convertly_core.infra.batches`).
"""

import json
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys, reads
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import BatchStatus
from convertly_core.infra.scripts import (
    CANCEL_FN,
    CREATE_BATCH,
    EMIT_FN,
    END_UNPACK,
    KEEP_LISTED_FN,
    OPEN_BATCH_FN,
    CreateBatchOutcome,
    cancel_args,
    create_batch_args,
    end_unpack_args,
    finished_expiry,
    load_lua,
    session_ttl_ms,
)
from convertly_core.infra.store import release_files

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.records import BatchRecord, ConversionRecord, FileRecord

_CREATE_UNPACKING: Final = OPEN_BATCH_FN + load_lua("convertly_api.batches", "create_unpacking.lua")

_CANCEL_BATCH: Final = (
    EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua("convertly_api.batches", "cancel_batch.lua")
)


async def _open_batches(redis: Redis, owner: str) -> list[str]:
    """The ids in ``batches:open:{owner}``, sorted, for a script that checks the limit."""
    return sorted(str(member) for member in await redis.smembers(keys.batches_open_owner(owner)))


async def create_unpacking_batch(
    redis: Redis, batch: BatchRecord, archive: FileRecord, *, now: int, open_limit: int
) -> CreateBatchOutcome:
    """Store `batch` as ``unpacking`` and pin its zip; it counts as one of the owner's open batches.

    Returns `CreateBatchOutcome.CREATED`, `SOURCE_GONE` when the zip is gone, expired or another
    session's, or `TOO_MANY_OPEN` when the owner already has `open_limit` unfinished batches.
    """
    open_batches = await _open_batches(redis, batch.owner)
    script_keys = [
        keys.batch(batch.id),
        keys.file(archive.id),
        keys.file_pins(archive.id),
        keys.BATCHES_OPEN,
        keys.batches_open_owner(batch.owner),
        keys.batches_owner(batch.owner),
        *(keys.batch(open_id) for open_id in open_batches),
    ]
    argv = [
        batch.owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        json.dumps({"id": batch.id, "hash": batch.to_hash()}),
        *open_batches,
    ]
    outcome = await redis.eval(_CREATE_UNPACKING, len(script_keys), *script_keys, *argv)
    return CreateBatchOutcome(int(outcome))


async def cancel_unpacking(redis: Redis, batch: BatchRecord, *, now: int) -> bool:
    """End `batch` ``cancelled`` while it is still ``unpacking``, releasing its zip pin.

    False when it no longer unpacks (the worker created its items, or ended it, first).
    """
    script_keys, argv = end_unpack_args(batch, BatchStatus.CANCELLED, None, now=now)
    return bool(await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv))


async def release_extracted(redis: Redis, batch: BatchRecord, *, now: int) -> None:
    """Release the uploads the worker extracted from `batch`'s zip, as far as nothing pins them.

    A file a running item still pins stays for the expiry sweep; one already gone or not the
    batch owner's is skipped.
    """
    ids = [entry_file_id(batch.id, index) for index in range(batch.extracted)]
    extracted = [file for file in await reads.load_files(redis, ids) if file is not None]
    await release_files(redis, extracted, now=now)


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
    active = sorted(str(member) for member in await redis.smembers(keys.convs_active(owner)))
    script_keys, argv = create_batch_args(
        batch,
        items,
        order,
        active_members=active,
        open_batches=await _open_batches(redis, owner),
        now=now,
        active_limit=active_limit,
        open_limit=open_limit,
    )
    outcome = await redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv)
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
