"""Releasing files and ending unpacking batches, shared by the API, the worker and the scheduler.

Loading records is `convertly_core.infra.reads`. Core never depends on Redis at run time: the
caller passes its own client, so `redis` is only imported for type checking.
"""

from typing import TYPE_CHECKING

from convertly_core.infra.items import entry_file_id
from convertly_core.infra.reads import load_batch, load_files
from convertly_core.infra.records import BatchStatus
from convertly_core.infra.scripts import (
    END_UNPACK,
    RELEASE_FILE,
    end_unpack_args,
    release_file_args,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from redis.asyncio import Redis

    from convertly_core.infra.records import BatchRecord, FileRecord, StoredError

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
