"""Fail conversions that waited too long in a queue.

The usual case is a queue no live worker serves: its conversions would otherwise wait (and keep
their source file pinned) until the file expires.
"""

import logging
from typing import TYPE_CHECKING, Final

from convertly_core.errors import ErrorCode
from convertly_core.infra import keys
from convertly_core.infra.reads import load_batches, load_conversion, load_conversions
from convertly_core.infra.records import BatchRecord, ConversionStatus, StoredError
from convertly_core.settings import settings
from convertly_scheduler.dispatcher import fail_waiting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

QUEUES: Final = ("fast", "slow")
CHUNK: Final = 500  # list entries read per LRANGE
TIMED_OUT: Final = StoredError(
    code=ErrorCode.TIMEOUT, message="The conversion waited too long in the queue."
)


async def _chunks(redis: Redis, key: str) -> AsyncIterator[str]:
    """The entries of the list `key`, `CHUNK` at a time."""
    start = 0
    while chunk := await redis.lrange(key, start, start + CHUNK - 1):
        for entry in chunk:
            yield str(entry)
        start += CHUNK


async def fail_waiting_too_long(redis: Redis, *, now: int) -> int:
    """Fail every ``not_started`` conversion queued for `queue_timeout_seconds` or more.

    The wait counts from when it joined its pending list (`waiting_since`): its creation, or a
    batch item's release from ``held``.

    `now` is epoch milliseconds. Returns the number failed.

    Every overdue id is collected before any is failed: failing one takes it off its pending
    list, which would shift the entries behind it and make an index walk skip them. The
    dispatcher rotates the sessions list while this walks it, so a session may be seen twice or
    missed in one pass; that is harmless, the next pass gets it. A conversion a worker started
    since it was collected is left alone: `fail_waiting` finishes only a ``not_started`` one.
    """
    cutoff = now - int(settings.queue_timeout_seconds * 1000)
    overdue = []
    for queue in QUEUES:
        async for owner in _chunks(redis, keys.pending_sessions(queue)):
            async for conv_id in _chunks(redis, keys.pending(queue, owner)):
                conv = await load_conversion(redis, conv_id)
                if (
                    conv is not None
                    and conv.status is ConversionStatus.NOT_STARTED
                    and conv.waiting_since <= cutoff
                ):
                    overdue.append(conv)
    failed = 0
    for conv in overdue:
        if await fail_waiting(redis, conv, TIMED_OUT):
            failed += 1
            logger.warning(f"Conversion {conv.id} waited too long in the {conv.queue} queue")
    return failed


def _last_release(batch: BatchRecord) -> int:
    return batch.created_at if batch.released_at is None else batch.released_at


async def _open_batches(redis: Redis) -> list[BatchRecord]:
    """Every open batch that is still there and not final, in id order (one round trip)."""
    ids = sorted(str(member) for member in await redis.smembers(keys.BATCHES_OPEN))
    return [
        batch
        for batch in await load_batches(redis, ids)
        if batch is not None and not batch.status.finished
    ]


async def _fail_held(redis: Redis, batch: BatchRecord) -> int:
    held = [str(conv_id) for conv_id in await redis.lrange(keys.batch_held(batch.id), 0, -1)]
    failed = 0
    for conv in await load_conversions(redis, held):
        if conv is not None and await fail_waiting(redis, conv, TIMED_OUT):
            failed += 1
    if failed:
        logger.warning(f"Batch {batch.id}: {failed} items waited too long for a slot")
    return failed


async def fail_held_too_long(redis: Redis, *, now: int) -> int:
    """Fail the held items of every owner whose batches released none for `queue_timeout_seconds`.

    Held items are on no pending list, so `fail_waiting_too_long` never sees them; without this
    a session whose slots never free up would wait forever. Free slots are the owner's and go to
    its oldest batch first, so a later batch releases nothing while earlier ones run: the wait
    counts from the owner's last release across all its open batches (`released_at`, a batch's
    creation before any), not per batch. A session that keeps releasing items never times out.
    Returns the number failed. A failed item stays on its held list until a release pops it (it
    is no longer held, so it is only popped) or its batch finishes.
    """
    cutoff = now - int(settings.queue_timeout_seconds * 1000)
    by_owner: dict[str, list[BatchRecord]] = {}
    for batch in await _open_batches(redis):
        by_owner.setdefault(batch.owner, []).append(batch)
    failed = 0
    for batches in by_owner.values():
        if max(_last_release(batch) for batch in batches) > cutoff:
            continue
        for batch in batches:
            failed += await _fail_held(redis, batch)
    return failed
