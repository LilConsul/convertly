"""Requeue the conversions whose worker died or no longer runs them.

A conversion is leased while it is ``in_progress`` and ``worker:{conv.worker}`` exists; the
worker's heartbeat renews that key. Every conversion in ``convs:running`` whose worker key is
gone lost its worker: it goes back to the front of its session's pending list (attempts kept)
while it has starts left, else it fails. A conversion with a cancel request is cancelled
instead, never requeued.

A worker reads its jobs from the queue streams as a consumer named after its worker id. A
consumer whose ``worker:{id}`` is gone is dead: its unacked messages would count as in flight
until taskiq claims them ten minutes later, so recovery acks them and deletes the consumer. A
message whose attempt never started goes back on its session's pending list first; one whose
conversion started is recovered through ``convs:running``.

A live worker can also lose a job without its key going away (a Redis call that failed or
was retried left the lease behind). Such a job is lost too once the worker's heartbeat, taken
after the job started and at least two beats after it, no longer lists it in ``current_jobs``.
"""

import json
import logging
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, ValidationError
from redis.exceptions import ResponseError
from taskiq.message import TaskiqMessage

from convertly_core.engine.jobs import UNPACK_TASK, UnpackJob
from convertly_core.errors import BatchErrorCode, ErrorCode
from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.reads import load_batch, load_conversion
from convertly_core.infra.records import (
    BatchError,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import (
    FINISH,
    REPEND,
    REQUEUE,
    finish_args,
    repend_args,
    requeue_args,
)
from convertly_core.infra.store import end_unpacking
from convertly_core.settings import settings
from convertly_scheduler.dispatcher import WORKERS_GROUP
from convertly_scheduler.functions import DROP_STALE_RUNNING, drop_stale_running_args

if TYPE_CHECKING:
    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

STOPPED: Final = ErrorCode.CONVERSION_FAILED
# Pending entries of a dead consumer read per XPENDING call.
PENDING_BATCH: Final = 100


class _Delivery(BaseModel):
    """What a queue message names: the conversion and the attempt (a `Job`'s fields)."""

    conversion_id: str
    attempt: int = 1


async def _finish(
    redis: Redis, conv: ConversionRecord, status: ConversionStatus, errors: list[StoredError]
) -> int:
    script_keys, argv = finish_args(conv, status, worker=conv.worker, errors=errors, now=now_ms())
    return int(await call(redis, FINISH, script_keys, argv))


async def _recover(redis: Redis, conv: ConversionRecord) -> bool:
    """Move one lost conversion; False when it was not ours to move any more.

    Each function checks the lease against the worker just seen dead (`conv.worker`), so a worker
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
    return bool(await call(redis, REQUEUE, script_keys, argv))


async def _still_running(redis: Redis, conv: ConversionRecord, *, now: int) -> bool:
    """Whether `conv`'s worker is alive and, as far as its heartbeat tells, still runs it.

    The worker no longer runs it when a beat taken after the start (``beat_at`` newer than
    ``started_at``) does not list it, and the start is two beats old, so a beat that was
    already on its way when the job started cannot drop it.
    """
    # No worker counts as lost: START always sets it in the same function that starts the run.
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
        conv = await load_conversion(redis, conv_id)
        if conv is None or conv.status is not ConversionStatus.IN_PROGRESS:
            script_keys, argv = drop_stale_running_args(conv_id)
            await call(redis, DROP_STALE_RUNNING, script_keys, argv)
            continue
        if await _still_running(redis, conv, now=now_ms()):
            continue
        moved += await _recover(redis, conv)
    return moved


async def _message(
    redis: Redis, stream: str, message_id: str
) -> tuple[bytes | str, TaskiqMessage] | None:
    """A taskiq stream entry's raw data and message; None when gone or malformed."""
    entries = await redis.xrange(stream, message_id, message_id)
    fields = entries[0][1] if entries is not None and len(entries) > 0 else None
    data = None if fields is None else fields.get("data")
    if data is None:
        return None
    try:
        return data, TaskiqMessage.model_validate_json(data)
    except ValidationError:
        return None


def _delivery(message: TaskiqMessage) -> _Delivery | None:
    """The conversion and attempt a conversion message carries; None when malformed."""
    try:
        return _Delivery.model_validate(message.args[0])
    except IndexError, ValidationError:
        return None


async def _requeue_unpack(
    redis: Redis, stream: str, message_id: str, data: bytes | str, message: TaskiqMessage
) -> None:
    """Put an unpack message of a dead consumer back on its stream, then ack the old entry.

    Unpacking is idempotent (derived file ids, ``TAKE_UPLOAD`` takes nothing twice), so another
    worker simply carries on. Each loss is counted on the batch (``unpack_attempts``): a zip that
    stopped `job_max_attempts` workers (one that runs them out of memory) fails its batch
    instead of stopping every worker in turn. A malformed message, or one whose batch no longer
    unpacks, is only acked.
    """
    try:
        job = UnpackJob.model_validate(message.args[0])
    except IndexError, ValidationError:
        job = None
    batch = None if job is None else await load_batch(redis, job.batch_id)
    if batch is None or batch.status is not BatchStatus.UNPACKING:
        logger.warning(f"Acking unpack message {message_id} of {stream}: no batch unpacks it")
        await redis.xack(stream, WORKERS_GROUP, message_id)
        return
    attempts = int(await redis.hincrby(keys.batch(batch.id), "unpack_attempts", 1))
    if attempts >= settings.job_max_attempts:
        logger.warning(f"Unpack of batch {batch.id} lost its worker {attempts} times; failing")
        error = BatchError(
            code=BatchErrorCode.UNPACK_LOST,
            message=f"The worker unpacking this zip stopped {attempts} times.",
        )
        await end_unpacking(redis, batch, BatchStatus.FAILED, error, now=now_ms())
    else:
        logger.info(f"Unpack of batch {batch.id} lost its worker; queued again")
        await redis.xadd(stream, {"data": data})
    await redis.xack(stream, WORKERS_GROUP, message_id)


async def _release(redis: Redis, stream: str, message_id: str) -> None:
    """Ack one message of a dead consumer, putting an attempt that never started back first."""
    raw = await _message(redis, stream, message_id)
    if raw is not None and raw[1].task_name == UNPACK_TASK:
        await _requeue_unpack(redis, stream, message_id, *raw)
        return
    delivery = None if raw is None else _delivery(raw[1])
    conv = None if delivery is None else await load_conversion(redis, delivery.conversion_id)
    if delivery is None or conv is None:
        logger.warning(f"Acking message {message_id} of {stream}: no conversion to put back")
        await redis.xack(stream, WORKERS_GROUP, message_id)
        return
    script_keys, argv = repend_args(
        conv, stream=stream, group=WORKERS_GROUP, message_id=message_id, attempt=delivery.attempt
    )
    if await call(redis, REPEND, script_keys, argv):
        logger.info(f"Conversion {conv.id} never started on a dead worker; queued again")


async def _remove_consumer(redis: Redis, stream: str, consumer: str) -> None:
    """Release every message `consumer` holds on `stream`, then delete it from the group."""
    while entries := await redis.xpending_range(
        stream, WORKERS_GROUP, "-", "+", PENDING_BATCH, consumername=consumer
    ):
        for entry in entries:
            await _release(redis, stream, str(entry["message_id"]))
    await redis.xgroup_delconsumer(stream, WORKERS_GROUP, consumer)
    logger.info(f"Removed the dead consumer {consumer} from {stream}")


async def reap_dead_consumers(redis: Redis) -> int:
    """Remove the stream consumers whose worker is gone; return how many."""
    removed = 0
    for stream in (keys.QUEUE_FAST, keys.QUEUE_SLOW):
        try:
            consumers = await redis.xinfo_consumers(stream, WORKERS_GROUP)
        except ResponseError:  # no stream or no group yet
            continue
        for consumer in consumers:
            name = str(consumer["name"])
            if await redis.exists(keys.worker(name)):
                continue
            await _remove_consumer(redis, stream, name)
            removed += 1
    return removed
