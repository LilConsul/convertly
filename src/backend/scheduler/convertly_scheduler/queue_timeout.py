"""Fail conversions that waited too long in a queue.

The usual case is a queue no live worker serves: its conversions would otherwise wait (and keep
their source file pinned) until the file expires.
"""

import logging
from typing import TYPE_CHECKING, Final

from convertly_core.errors import ErrorCode
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionStatus, StoredError
from convertly_core.settings import settings
from convertly_scheduler.dispatcher import fail_waiting, load_conversion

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
                    and conv.created_at <= cutoff
                ):
                    overdue.append(conv)
    failed = 0
    for conv in overdue:
        if await fail_waiting(redis, conv, TIMED_OUT):
            failed += 1
            logger.warning(f"Conversion {conv.id} waited too long in the {conv.queue} queue")
    return failed


async def _held(redis: Redis, batch_id: str) -> list[str]:
    return [str(i) for i in await redis.lrange(keys.batch_held(batch_id), 0, -1)]


async def fail_held_too_long(redis: Redis, *, now: int) -> int:
    """Fail every held item of an open batch created `queue_timeout_seconds` or more ago.

    Held items are on no pending list, so `fail_waiting_too_long` never sees them; without this
    a batch whose slots never free up would wait forever. Returns the number failed. A failed
    item stays on the held list until a release pops it (it is no longer held, so it is only
    popped) or the batch finishes.
    """
    cutoff = now - int(settings.queue_timeout_seconds * 1000)
    failed = 0
    for batch_id in sorted(str(b) for b in await redis.smembers(keys.BATCHES_OPEN)):
        created = await redis.hget(keys.batch(batch_id), "created_at")
        if created is None or int(created) > cutoff:
            continue
        overdue = [
            await load_conversion(redis, conv_id) for conv_id in await _held(redis, batch_id)
        ]
        here = sum([bool(c and await fail_waiting(redis, c, TIMED_OUT)) for c in overdue])
        if here:
            logger.warning(f"Batch {batch_id}: {here} items waited too long for a free slot")
        failed += here
    return failed
