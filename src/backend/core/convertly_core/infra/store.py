"""Batches stored and ended, files released: shared by the API, the worker and the scheduler.

Loading records is `convertly_core.infra.reads`. Core never depends on Redis at run time: the
caller passes its own client, so `redis` is only imported for type checking.
"""

from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.reads import load_batch, load_files
from convertly_core.infra.records import BatchStatus
from convertly_core.infra.scripts import (
    CREATE_BATCH,
    CREATE_UNPACKED,
    END_UNPACK,
    RELEASE_FILE,
    STORE_UNPACKING,
    CreateBatchOutcome,
    create_batch_args,
    create_unpacked_args,
    end_unpack_args,
    release_file_args,
    store_unpacking_args,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from redis.asyncio import Redis

    from convertly_core.infra.functions import Function
    from convertly_core.infra.records import (
        BatchError,
        BatchRecord,
        ConversionRecord,
        FileRecord,
    )

# The statuses a batch ended before its items existed can have: nothing will use its files.
_ENDED_UNPACKING = frozenset({BatchStatus.CANCELLED, BatchStatus.FAILED})


async def release_files(redis: Redis, files: Iterable[FileRecord], *, now: int) -> None:
    """Drop the owner's reference to each file (`RELEASE_FILE`); a pinned one stays to expire."""
    for file in files:
        script_keys, argv = release_file_args(
            file.id, owner=file.owner, sha256=file.sha256, now=now
        )
        await call(redis, RELEASE_FILE, script_keys, argv)


async def release_extracted(redis: Redis, batch_id: str, *, now: int) -> None:
    """Release the files taken from the batch's zip, as far as nothing pins them.

    Reads ``extracted`` afresh: `TAKE_UPLOAD` advances it with every file it takes, and takes
    nothing once the batch stopped unpacking, so a batch ended first and released after has
    every file of it found, even those of a worker that died. A file a running item still pins
    stays for the expiry sweep; one already gone or not the batch owner's is skipped.
    """
    batch = await load_batch(redis, batch_id)
    if batch is None:
        return
    ids = [entry_file_id(batch.id, index) for index in range(batch.extracted)]
    files = [file for file in await load_files(redis, ids) if file is not None]
    await release_files(redis, [file for file in files if file.owner == batch.owner], now=now)


async def _active(redis: Redis, owner: str) -> list[str]:
    return sorted(str(member) for member in await redis.smembers(keys.convs_active(owner)))


async def _open(redis: Redis, owner: str) -> list[str]:
    return sorted(str(member) for member in await redis.smembers(keys.batches_open_owner(owner)))


async def _run(
    redis: Redis, function: Function, args: tuple[list[str], list[str]]
) -> CreateBatchOutcome:
    script_keys, argv = args
    return CreateBatchOutcome(int(await call(redis, function, script_keys, argv)))


async def store_batch(
    redis: Redis,
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    now: int,
) -> CreateBatchOutcome:
    """Store the file batch `batch` and its new `items` (stage ``held``), release what fits.

    `CREATE_BATCH`, within `max_open_batches`, after reading the owner's active conversions and
    open batches. `order` is every item id in submit order, reused ones included.
    """
    args = create_batch_args(
        batch,
        items,
        order,
        active_members=await _active(redis, batch.owner),
        open_batches=await _open(redis, batch.owner),
        now=now,
        active_limit=settings.max_active_conversions,
        open_limit=settings.max_open_batches,
    )
    return await _run(redis, CREATE_BATCH, args)


async def store_unpacking(redis: Redis, batch: BatchRecord, *, now: int) -> CreateBatchOutcome:
    """Store the zip batch `batch` ``unpacking``, keeping its zip (`STORE_UNPACKING`).

    Within `max_open_batches`, after reading the owner's open batches. It has no items yet: the
    worker creates them with `store_unpacked`.
    """
    args = store_unpacking_args(
        batch,
        open_batches=await _open(redis, batch.owner),
        now=now,
        open_limit=settings.max_open_batches,
    )
    return await _run(redis, STORE_UNPACKING, args)


async def store_unpacked(
    redis: Redis,
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    now: int,
) -> CreateBatchOutcome:
    """Store the unpacked zip batch `batch` and its new `items`, release what fits.

    `CREATE_UNPACKED`, only while the stored batch is still ``unpacking``; no limit is checked
    (the batch counts since `store_unpacking`).
    """
    args = create_unpacked_args(
        batch,
        items,
        order,
        active_members=await _active(redis, batch.owner),
        now=now,
        active_limit=settings.max_active_conversions,
    )
    return await _run(redis, CREATE_UNPACKED, args)


async def end_unpacking(
    redis: Redis, batch: BatchRecord, status: BatchStatus, error: BatchError | None, *, now: int
) -> bool:
    """End the unpacking `batch` as `status` (`END_UNPACK`), then release the files taken for it.

    True when it ended here. The files are released whenever the batch ended before its items
    existed (here, or by a cancel, a failure or the timeout meanwhile); a batch that went on
    (``in_progress``) keeps them for its items.
    """
    script_keys, argv = end_unpack_args(batch, status, error, now=now)
    ended = bool(await call(redis, END_UNPACK, script_keys, argv))
    current = await load_batch(redis, batch.id)
    if current is not None and current.status in _ENDED_UNPACKING:
        await release_extracted(redis, batch.id, now=now)
    return ended
