"""Delete what has expired: file records, then blobs nobody uses, then leftovers on disk.

Files are never deleted by a Redis TTL, because the bytes would stay on disk. Every cleanup
interval the scheduler:

1. releases each expired file in ``files:expiry`` (`RELEASE_FILE`), after dropping its stale
   pins (a conversion that finished or is gone). A conversion still queued or running keeps its
   pin, so the file waits for it. The last reference to a blob puts it in ``blobs:orphan``;
2. deletes the orphan blobs older than ``BLOB_GRACE_SECONDS`` from disk, each only after
   `CLAIM_ORPHAN` confirmed that its count is still 0 (an upload of the same content in between
   rescues it);
3. removes the work directories that no running conversion owns any more.

Every reconcile interval it also checks the disk against Redis: blob files Redis does not know,
leaked ``blob:`` hashes at 0 that are missing from ``blobs:orphan``, and stale staged uploads.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import BatchStatus, ConversionStatus, FileRecord, RecordError
from convertly_core.infra.scripts import (
    CLAIM_ORPHAN,
    RELEASE_FILE,
    claim_orphan_args,
    release_file_args,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pathlib import Path

    from redis.asyncio import Redis

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# Statuses whose conversion no longer needs its source file.
_DONE: Final = frozenset(status.value for status in ConversionStatus if status.finished)


def _grace_ms() -> int:
    return int(settings.blob_grace_seconds * 1000)


def _cutoff_seconds(now: int) -> float:
    """The mtime (epoch seconds) before which a file on disk is past the grace at `now` (ms)."""
    return (now - _grace_ms()) / 1000


async def _drop_stale_pins(redis: Redis, file_id: str) -> None:
    """Unpin the conversions that finished or are gone; queued and running ones keep theirs.

    A zip's pin member is the id of the batch unpacking it: it stays while that batch is
    ``unpacking`` (a batch past it no longer reads the zip, its items pin their own files).

    Not atomic, and need not be: a finished conversion never runs again and a conversion id is
    never reused, so a pin judged stale stays stale. The same holds for a batch past
    ``unpacking``.
    """
    pins_key = keys.file_pins(file_id)
    for member in await redis.smembers(pins_key):
        conv_id = str(member)
        status = await redis.hget(keys.conv(conv_id), "status")
        if status is not None and str(status) not in _DONE:
            continue
        if status is None and await redis.hget(keys.batch(conv_id), "status") == (
            BatchStatus.UNPACKING
        ):
            continue
        await redis.srem(pins_key, conv_id)


async def _release_expired(redis: Redis, file_id: str, *, now: int) -> int:
    """Release one expired file: 1 released, -1 kept (pinned, malformed), 0 its entry dropped."""
    fields = await redis.hgetall(keys.file(file_id))
    if not fields:
        await redis.zrem(keys.FILES_EXPIRY, file_id)
        return 0
    try:
        record = FileRecord.from_hash(file_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"File {file_id} has a malformed record; keeping it")
        return -1
    await _drop_stale_pins(redis, file_id)
    script_keys, argv = release_file_args(
        file_id, owner=None, sha256=record.sha256, now=now, file_owner=record.owner
    )
    match int(await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)):
        case 1:
            return 1
        case 0:  # deleted meanwhile (the API's DELETE)
            await redis.zrem(keys.FILES_EXPIRY, file_id)
            return 0
        case _:
            return -1


async def sweep_expired_files(redis: Redis, *, now: int, batch: int = 500) -> int:
    """Release every file expired at `now` (epoch ms) that no live conversion pins.

    Reads ``files:expiry`` `batch` entries at a time; files that stay (pinned) are skipped over,
    so a full page of them never hides the expired files behind it. Returns how many were
    released.
    """
    released = kept = 0
    while True:
        page = await redis.zrangebyscore(keys.FILES_EXPIRY, "-inf", now, start=kept, num=batch)
        if not page:
            break
        for member in page:
            match await _release_expired(redis, str(member), now=now):
                case 1:
                    released += 1
                case -1:
                    kept += 1
                case _:
                    pass
    if released:
        logger.info(f"Cleanup released {released} expired files")
    return released


async def _claim_and_delete(
    redis: Redis, storage: Storage, sha256: str, *, older_than: int | None
) -> bool:
    """Delete a blob from disk once `CLAIM_ORPHAN` claimed it; False when it was not claimed.

    An upload or a result of the same content may take the blob between the claim and the
    delete. Its own re-check (`Storage.finish_save`, after its script) only helps if it runs
    after the bytes are gone, so the blob is first moved aside, then ``blob:{sha256}`` is
    checked: if it exists again, the bytes go back. Whichever side runs last finds the blob
    missing and restores it, so a taken blob is never left deleted.
    """
    script_keys, argv = claim_orphan_args(sha256, older_than=older_than)
    if not int(await redis.eval(CLAIM_ORPHAN, len(script_keys), *script_keys, *argv)):
        return False
    try:
        detached = await asyncio.to_thread(storage.detach, sha256)
    except ValueError:
        logger.warning(f"Dropped an orphan entry that is not a sha256: {sha256!r}")
        return False
    if detached is None:
        return True
    if await redis.exists(keys.blob(sha256)):
        logger.warning(f"Blob {sha256} was taken again while being deleted; keeping it")
        await asyncio.to_thread(storage.finish_save, detached, sha256)
        return False
    await asyncio.to_thread(detached.unlink, missing_ok=True)
    return True


async def delete_orphan_blobs(redis: Redis, storage: Storage, *, now: int) -> int:
    """Delete the blobs orphaned for at least the grace at `now` (epoch ms); return how many."""
    cutoff = now - _grace_ms()
    deleted = freed = 0
    for member in await redis.zrangebyscore(keys.BLOBS_ORPHAN, "-inf", cutoff):
        sha256 = str(member)
        size = await redis.hget(keys.blob(sha256), "size")
        if await _claim_and_delete(redis, storage, sha256, older_than=cutoff):
            deleted += 1
            freed += int(size) if size is not None and str(size).isdigit() else 0
    if deleted:
        logger.info(f"Cleanup deleted {deleted} orphan blobs, {freed} bytes freed")
    return deleted


async def _leased(redis: Redis, conv_id: str) -> bool:
    """Whether a live worker holds the conversion (``in_progress`` and its worker key alive)."""
    status, worker = await redis.hmget(keys.conv(conv_id), ["status", "worker"])
    if status != ConversionStatus.IN_PROGRESS or worker is None:
        return False
    return bool(await redis.exists(keys.worker(str(worker))))


async def remove_dead_work_dirs(redis: Redis, storage: Storage, *, now: int) -> int:
    """Remove the work dirs older than the grace whose conversion no live worker holds.

    A worker removes its own work dir when a job ends; this catches those of dead workers. A
    queued job whose dir goes is not harmed: the dispatcher and the engine create it again.
    """
    cutoff = _cutoff_seconds(now)
    removed = 0
    for name, mtime in await asyncio.to_thread(lambda: list(storage.work_dirs())):
        if mtime >= cutoff or await _leased(redis, name):
            continue
        await asyncio.to_thread(storage.remove_work_dir, name)
        removed += 1
    if removed:
        logger.info(f"Cleanup removed {removed} work dirs of dead workers")
    return removed


async def _requeue_leaked_orphans(redis: Redis, *, now: int) -> int:
    """Put every ``blob:`` hash at 0 references that ``blobs:orphan`` misses back in it."""
    requeued = 0
    async for key in redis.scan_iter(match=keys.BLOB_PATTERN):
        refs = await redis.hget(str(key), "refs")
        if refs is not None and int(refs) > 0:
            continue
        sha256 = str(key).removeprefix("blob:")
        if bool(await redis.zadd(keys.BLOBS_ORPHAN, {sha256: now}, nx=True)):
            requeued += 1
    return requeued


def _unlink_all(paths: list[Path]) -> int:
    for path in paths:
        path.unlink(missing_ok=True)
    return len(paths)


async def reconcile(redis: Redis, storage: Storage, *, now: int) -> int:
    """Check the disk against Redis at `now` (epoch ms); return how many files were deleted.

    Deletes blob files older than the grace that have no ``blob:`` hash (claimed first, so an
    upload taking the blob right now keeps it) and staged files in ``tmp/`` older than the
    grace; requeues leaked zero-reference blobs into ``blobs:orphan``.
    """
    cutoff = _cutoff_seconds(now)
    unknown = 0
    for sha256, mtime in await asyncio.to_thread(lambda: list(storage.blob_paths())):
        if mtime < cutoff and await _claim_and_delete(redis, storage, sha256, older_than=None):
            unknown += 1
    requeued = await _requeue_leaked_orphans(redis, now=now)
    temp = await asyncio.to_thread(lambda: _unlink_all(list(storage.stale_temp_files(cutoff))))
    if unknown or requeued or temp:
        logger.info(
            f"Reconcile deleted {unknown} unknown blobs and {temp} stale temp files, "
            f"requeued {requeued} leaked orphan blobs"
        )
    return unknown + temp
