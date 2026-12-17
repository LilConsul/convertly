"""Batches stored and ended, files released: shared by the API, the worker and the scheduler.

Loading records is `convertly_core.infra.reads`. Core never depends on Redis at run time: the
caller passes its own client, so `redis` is only imported for type checking.
"""

from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.reads import load_batch, load_files
from convertly_core.infra.records import BatchStatus
from convertly_core.infra.scripts import (
    CREATE_BATCH,
    END_UNPACK,
    RELEASE_FILE,
    CreateBatchOutcome,
    create_batch_args,
    end_unpack_args,
    release_file_args,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from redis.asyncio import Redis

    from convertly_core.infra.records import (
        BatchRecord,
        ConversionRecord,
        FileRecord,
        StoredError,
    )

# The statuses a batch ended before its items existed can have: nothing will use its files.
_ENDED_UNPACKING = frozenset({BatchStatus.CANCELLED, BatchStatus.FAILED})


async def release_files(redis: Redis, files: Iterable[FileRecord], *, now: int) -> None:
    """Drop the owner's reference to each file (`RELEASE_FILE`); a pinned one stays to expire."""
    for file in files:
        script_keys, argv = release_file_args(
            file.id, owner=file.owner, sha256=file.sha256, now=now
        )
        await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)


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


async def store_batch(  # noqa: PLR0913 - keyword-only: the clock, the limit and the guard
    redis: Redis,
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    now: int,
    open_limit: int | None,
    expect: BatchStatus | None = None,
) -> CreateBatchOutcome:
    """Store `batch` and its new `items` (stage ``held``), then release what fits (`CREATE_BATCH`).

    Reads what the script needs (the owner's active conversions and open batches) first. The API
    creates a file batch, or stores a zip batch ``unpacking`` with no items, which pins its zip;
    the worker creates that batch's items, expecting ``unpacking`` and with no `open_limit` (the
    batch counts already). `order` is every item id in submit order, reused ones included.
    """
    owner = batch.owner
    active = sorted(str(member) for member in await redis.smembers(keys.convs_active(owner)))
    listed = [] if open_limit is None else await redis.smembers(keys.batches_open_owner(owner))
    script_keys, argv = create_batch_args(
        batch,
        items,
        order,
        active_members=active,
        open_batches=sorted(str(member) for member in listed),
        now=now,
        active_limit=settings.max_active_conversions,
        open_limit=open_limit,
        expect=expect,
    )
    return CreateBatchOutcome(
        int(await redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv))
    )


async def end_unpacking(
    redis: Redis, batch: BatchRecord, status: BatchStatus, error: StoredError | None, *, now: int
) -> bool:
    """End the unpacking `batch` as `status` (`END_UNPACK`), then release the files taken for it.

    True when it ended here. The files are released whenever the batch ended before its items
    existed (here, or by a cancel, a failure or the timeout meanwhile); a batch that went on
    (``in_progress``) keeps them for its items.
    """
    script_keys, argv = end_unpack_args(batch, status, error, now=now)
    ended = bool(await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv))
    current = await load_batch(redis, batch.id)
    if current is not None and current.status in _ENDED_UNPACKING:
        await release_extracted(redis, batch.id, now=now)
    return ended
