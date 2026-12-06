"""Requeue the conversions whose worker died or no longer runs them.

A conversion is leased while it is ``in_progress`` and ``worker:{conv.worker}`` exists; the
worker's heartbeat renews that key. Every conversion in ``convs:running`` whose worker key is
gone lost its worker: it goes back to the front of its session's pending list (attempts kept)
while it has starts left, else it fails. A conversion with a cancel request is cancelled
instead, never requeued.

A live worker can also lose a job without its key going away (a Redis call that failed or
was retried left the lease behind). Such a job is lost too once the worker's heartbeat, taken
after the job started and at least two beats after it, no longer lists it in ``current_jobs``.
"""

import json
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


async def _still_running(redis: Redis, conv: ConversionRecord, *, now: int) -> bool:
    """Whether `conv`'s worker is alive and, as far as its heartbeat tells, still runs it.

    The worker no longer runs it when a beat taken after the start (``beat_at`` newer than
    ``started_at``) does not list it, and the start is two beats old, so a beat that was
    already on its way when the job started cannot drop it.
    """
    # No worker counts as lost: START always sets it in the same script that starts the run.
    if conv.worker is None:
        return False
    worker_key = keys.worker(conv.worker)
    if not await redis.exists(worker_key):
        return False
    beat_at, current_jobs = await redis.hmget(worker_key, ["beat_at", "current_jobs"])
    if beat_at is None or current_jobs is None or conv.started_at is None:
        return True
    due = conv.started_at + 2 * settings.worker_heartbeat_seconds * 1000
    if int(beat_at) <= conv.started_at or now < due or conv.id in json.loads(current_jobs):
        return True
    logger.warning(f"Worker {conv.worker} is alive but no longer runs conversion {conv.id}")
    return False


async def recover_lost_jobs(redis: Redis) -> int:
    """Requeue, fail or cancel every running conversion that lost its worker; return how many."""
    moved = 0
    for member in await redis.zrange(keys.CONVS_RUNNING, 0, -1):
        conv_id = str(member)
        conv = await _load(redis, conv_id)
        if conv is None or conv.status is not ConversionStatus.IN_PROGRESS:
            await redis.zrem(keys.CONVS_RUNNING, conv_id)
            continue
        if await _still_running(redis, conv, now=now_ms()):
            continue
        moved += await _recover(redis, conv)
    return moved
