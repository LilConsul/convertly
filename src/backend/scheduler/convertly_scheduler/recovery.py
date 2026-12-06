"""Requeue the conversions whose worker died.

A conversion is leased while it is ``in_progress`` and ``worker:{conv.worker}`` exists; the
worker's heartbeat renews that key. Every conversion in ``convs:running`` whose worker key is
gone lost its worker: it goes back to the front of its session's pending list (attempts kept)
while it has starts left, else it fails. A conversion with a cancel request is cancelled
instead, never requeued.
"""

import logging
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    RecordError,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import FINISH, REQUEUE, finish_args, requeue_args
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

STOPPED: Final = "conversion_failed"


async def _load(redis: Redis, conv_id: str) -> ConversionRecord | None:
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    try:
        return ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"Conversion {conv_id} has a malformed record")
        return None


async def _finish(
    redis: Redis, conv: ConversionRecord, status: ConversionStatus, errors: list[StoredError]
) -> int:
    script_keys, argv = finish_args(conv, status, worker=conv.worker, errors=errors, now=now_ms())
    return int(await redis.eval(FINISH, len(script_keys), *script_keys, *argv))


async def _recover(redis: Redis, conv: ConversionRecord) -> bool:
    """Move one lost conversion; False when it was not ours to move any more.

    Each script checks the lease against the worker just seen dead (`conv.worker`), so a worker
    that re-started the conversion since the load keeps it.
    """
    if conv.cancel:
        logger.info(f"Conversion {conv.id} lost its worker with a cancel pending; cancelling")
        return bool(await _finish(redis, conv, ConversionStatus.CANCELLED, []))
    if conv.attempts >= settings.job_max_attempts:
        logger.warning(f"Conversion {conv.id} lost its worker {conv.attempts} times; failing")
        error = StoredError(
            code=STOPPED,
            message=f"The worker running this conversion stopped {conv.attempts} times.",
        )
        return bool(await _finish(redis, conv, ConversionStatus.FAILED, [error]))
    logger.info(f"Conversion {conv.id} lost its worker {conv.worker}; requeueing")
    script_keys, argv = requeue_args(conv, worker=conv.worker)
    return bool(await redis.eval(REQUEUE, len(script_keys), *script_keys, *argv))


async def recover_lost_jobs(redis: Redis) -> int:
    """Requeue, fail or cancel every running conversion whose worker is gone; return how many."""
    moved = 0
    for member in await redis.zrange(keys.CONVS_RUNNING, 0, -1):
        conv_id = str(member)
        conv = await _load(redis, conv_id)
        if conv is None or conv.status is not ConversionStatus.IN_PROGRESS:
            await redis.zrem(keys.CONVS_RUNNING, conv_id)
            continue
        # No worker counts as lost: START always sets it in the same script that starts the run.
        if conv.worker is not None and await redis.exists(keys.worker(conv.worker)):
            continue
        moved += await _recover(redis, conv)
    return moved
