"""Batches: queue zip unpacks, release held items into free slots, publish summaries, finish.

Every tick, for each batch in ``batches:open``: a zip batch still ``unpacking`` gets its
``convertly.unpack`` task queued on ``queue:fast`` once (``kicked_at`` marks it; a failed send
is retried next tick), or fails once it waited `queue_timeout_seconds`. For a batch in progress:
release as many held items as the owner has free
active slots (`RELEASE_HELD`), compute the counts from the items, publish them as a ``batch``
event when they changed, and once nothing is left unfinished set the final status
(``finish_batch.lua``). Counts are never kept as counters, so a missed event never leaves them
wrong: the next tick computes them again.
"""

import logging
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError
from taskiq.exceptions import SendTaskError
from taskiq.kicker import AsyncKicker

from convertly_core.engine.jobs import UNPACK_TASK, UnpackJob
from convertly_core.errors import ErrorCode
from convertly_core.infra import keys
from convertly_core.infra.batches import final_status, summarize
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    RecordError,
    StoredError,
)
from convertly_core.infra.scripts import (
    END_UNPACK,
    EVENTS_MAXLEN,
    RELEASE_HELD,
    end_unpack_args,
    load_lua,
    release_held_args,
    session_ttl_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis
    from redis.typing import EncodableT, FieldT
    from taskiq.abc.broker import AsyncBroker

    from convertly_core.infra.records import BatchSummary

logger = logging.getLogger(__name__)

_FINISH_BATCH: Final = load_lua("convertly_scheduler", "finish_batch.lua").replace(
    "{{EVENTS_MAXLEN}}", str(EVENTS_MAXLEN)
)
_MARK_KICKED: Final = load_lua("convertly_scheduler", "mark_kicked.lua")
UNPACK_TIMED_OUT: Final = StoredError(
    code=ErrorCode.TIMEOUT, message="The zip waited too long in the queue to be unpacked."
)


def _decoded(fields: Mapping[bytes | str, bytes | str]) -> dict[str, str]:
    return {str(k): str(v) for k, v in fields.items()}


async def _load(redis: Redis, ids: list[str]) -> dict[str, ConversionRecord]:
    """The conversions with these ids that still exist (a malformed one is left out)."""
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    found: dict[str, ConversionRecord] = {}
    for conv_id, row in zip(ids, rows, strict=True):
        if not row:
            continue
        try:
            found[conv_id] = ConversionRecord.from_hash(conv_id, _decoded(row))
        except RecordError:
            logger.warning(f"Skipping malformed conversion {conv_id} of a batch")
    return found


async def release(redis: Redis, batch: BatchRecord) -> int:
    """Release held items of `batch` into the owner's free active slots; the number released."""
    limit = settings.max_active_conversions
    head = [str(i) for i in await redis.lrange(keys.batch_held(batch.id), 0, limit - 1)]
    if not head:
        return 0
    members = sorted(str(m) for m in await redis.smembers(keys.convs_active(batch.owner)))
    script_keys, argv = release_held_args(
        batch.owner, batch.id, head, await _load(redis, head), members, limit=limit
    )
    return int(await redis.eval(RELEASE_HELD, len(script_keys), *script_keys, *argv))


async def publish(redis: Redis, batch: BatchRecord, summary: BatchSummary) -> bool:
    """Store `summary` and append a ``batch`` event, unless it is the one published last."""
    if summary == batch.summary:
        return False
    encoded = summary.model_dump_json()
    fields: dict[FieldT, EncodableT] = {
        "event": "batch",
        "batch_id": batch.id,
        "status": str(batch.status),
        "summary": encoded,
    }
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(keys.batch(batch.id), "summary", encoded)
        pipe.xadd(keys.batch_events(batch.id), fields, maxlen=EVENTS_MAXLEN, approximate=True)
        pipe.xadd(keys.session_events(batch.owner), fields, maxlen=EVENTS_MAXLEN, approximate=True)
        pipe.pexpire(keys.session_events(batch.owner), int(session_ttl_ms()))
        await pipe.execute()
    return True


async def finish(  # noqa: PLR0913 - keyword-only: the final state
    redis: Redis,
    batch: BatchRecord,
    status: BatchStatus,
    summary: BatchSummary,
    *,
    now: int,
    expires_at: int,
) -> bool:
    """Set the batch's final `status`; False when it was already final."""
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.batch_events(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(batch.owner),
        keys.session_events(batch.owner),
        # A zip batch's zip pin; a key that never exists (a batch id is no file id) otherwise.
        keys.file_pins(batch.source_archive or batch.id),
    ]
    argv = [
        batch.id,
        status,
        str(now),
        str(expires_at),
        session_ttl_ms(),
        summary.model_dump_json(),
    ]
    return bool(await redis.eval(_FINISH_BATCH, len(script_keys), *script_keys, *argv))


async def _time_out_unpack(redis: Redis, batch: BatchRecord, *, now: int) -> bool:
    """Fail a batch still unpacking `queue_timeout_seconds` or more after it was created.

    True when it was that old (failed now, or by a worker or a cancel just before).
    """
    if now - batch.created_at < int(settings.queue_timeout_seconds * 1000):
        return False
    script_keys, argv = end_unpack_args(batch, BatchStatus.FAILED, UNPACK_TIMED_OUT, now=now)
    if await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv):
        logger.warning(f"Batch {batch.id} waited too long to be unpacked")
    return True


async def kick_unpack(redis: Redis, broker: AsyncBroker, batch: BatchRecord, *, now: int) -> bool:
    """Queue the unpack task of a zip batch not queued yet, then mark it; True when queued.

    A failed send leaves the batch unmarked, so the next tick tries again. Unpacking is
    idempotent, so a send whose mark was lost (the scheduler died in between) is safe to repeat.
    """
    if batch.kicked_at is not None:
        return False
    job = UnpackJob(batch_id=batch.id, request_id=batch.request_id)
    try:
        await AsyncKicker(task_name=UNPACK_TASK, broker=broker, labels={}).kiq(
            job.model_dump(mode="json")
        )
    except RedisError, OSError, SendTaskError:
        logger.exception(f"Queueing the unpack of batch {batch.id} failed; retrying next tick")
        return False
    await redis.eval(_MARK_KICKED, 1, keys.batch(batch.id), str(now))
    return True


async def _tick(redis: Redis, broker: AsyncBroker, batch_id: str, *, now: int) -> None:
    fields = await redis.hgetall(keys.batch(batch_id))
    if not fields:
        await redis.srem(keys.BATCHES_OPEN, batch_id)
        return
    batch = BatchRecord.from_hash(batch_id, _decoded(fields))
    if batch.status is BatchStatus.UNPACKING:  # its items do not exist yet
        if not await _time_out_unpack(redis, batch, now=now):
            await kick_unpack(redis, broker, batch, now=now)
        return
    if batch.status is not BatchStatus.IN_PROGRESS:
        return  # final but not yet off the set
    # The owner's batch index lives while any of its batches is open: another batch's finish
    # may have set a TTL on it, which would drop this one from the list.
    await redis.persist(keys.batches_owner(batch.owner))
    await release(redis, batch)
    ids = [str(i) for i in await redis.lrange(keys.batch_items(batch_id), 0, -1)]
    found = await _load(redis, ids)
    summary = summarize([found.get(conv_id) for conv_id in ids], skipped=len(batch.skipped))
    await publish(redis, batch, summary)  # the final counts too, before `done`
    status = final_status(summary)
    if status is None:
        return
    latest = max((item.expires_at for item in found.values()), default=None)
    expires_at = latest if latest is not None else now + settings.file_ttl_seconds * 1000
    if await finish(redis, batch, status, summary, now=now, expires_at=expires_at):
        logger.info(f"Batch {batch_id} finished {status}")


async def _oldest_first(redis: Redis) -> list[str]:
    """The open batches, oldest first, so freed slots go to a session's earlier batch first."""
    ids = sorted(str(b) for b in await redis.smembers(keys.BATCHES_OPEN))
    async with redis.pipeline(transaction=False) as pipe:
        for batch_id in ids:
            pipe.hget(keys.batch(batch_id), "created_at")
        created = await pipe.execute()
    order = {i: int(c) if str(c or "").isdigit() else 0 for i, c in zip(ids, created, strict=True)}
    return sorted(ids, key=lambda batch_id: (order[batch_id], batch_id))


async def tick_batches(redis: Redis, broker: AsyncBroker, *, now: int) -> None:
    """Unpack, release, publish and finish every open batch; one failing never stops the rest.

    `broker` is the ``fast`` queue's, which zip unpacks run on.
    """
    for batch_id in await _oldest_first(redis):
        try:
            await _tick(redis, broker, batch_id, now=now)
        except RedisError, RecordError:
            logger.exception(f"Ticking batch {batch_id} failed")
