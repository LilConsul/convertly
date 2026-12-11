"""Fail conversions that waited too long in a queue.

The usual case is a queue no live worker serves: its conversions would otherwise wait (and keep
their source file pinned) until the file expires.
"""

import logging
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionStatus, StoredError
from convertly_core.settings import settings
from convertly_scheduler.dispatcher import _load, fail_waiting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

QUEUES: Final = ("fast", "slow")
CHUNK: Final = 500  # list entries read per LRANGE
TIMED_OUT: Final = StoredError(
    code="timeout", message="The conversion waited too long in the queue."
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
    list, which would shift the entries behind it and make an index walk skip them. (The
    sessions list is not touched by failing, and the single scheduler is the only one that
    removes from it.)
    """
    cutoff = now - int(settings.queue_timeout_seconds * 1000)
    overdue = []
    for queue in QUEUES:
        async for owner in _chunks(redis, keys.pending_sessions(queue)):
            async for conv_id in _chunks(redis, keys.pending(queue, owner)):
                conv = await _load(redis, conv_id)
                if (
                    conv is not None
                    and conv.status is ConversionStatus.NOT_STARTED
                    and conv.created_at <= cutoff
                ):
                    overdue.append(conv)
    for conv in overdue:
        await fail_waiting(redis, conv, TIMED_OUT)
        logger.warning(f"Conversion {conv.id} waited too long in the {conv.queue} queue; failed it")
    return len(overdue)
