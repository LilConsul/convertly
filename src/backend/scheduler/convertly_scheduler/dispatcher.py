"""Fair dispatch: hand queued conversions to the workers round-robin across sessions.

Each queue has a list of sessions with waiting work (``pending:{queue}:sessions``) and one
pending list per session (``pending:{queue}:{owner}``). Every tick the scheduler fills the
queue's free worker slots by taking the head of the first session's list, kicking its `Job`
into the queue's stream and moving the session to the back, so one session with many jobs
cannot starve the others.

The order is peek, kick, then advance (`scripts.ADVANCE`): a scheduler that dies after the
kick kicks the same attempt again next time, and the worker's start script skips the copy.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError
from taskiq.exceptions import SendTaskError
from taskiq.kicker import AsyncKicker

from convertly_core.engine.jobs import CONVERT_TASK, Job
from convertly_core.infra import keys
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    RecordError,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import (
    ADVANCE,
    EMIT_FN,
    FINISH,
    advance_args,
    finish_args,
    session_ttl_ms,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from redis.asyncio import Redis
    from taskiq import AsyncBroker

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# The consumer group the workers read the queue streams through.
WORKERS_GROUP: Final = "workers"
# Conversions skipped (gone, cancelled) in one dispatch beyond the free slots, so a long run of
# dead entries is worked off over a few ticks instead of holding one tick forever.
MAX_SKIPS: Final = 100
SOURCE_GONE: Final = StoredError(
    code="conversion_failed", message="The source file of this conversion is gone."
)
NOT_DISPATCHED: Final = StoredError(
    code="conversion_failed", message="This conversion could not be queued."
)

# Set the queue position of a conversion that is still waiting; never create a key. A changed
# position emits a ``progress`` / ``queued`` event carrying it.
# KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
# ARGV: position, conversion id, session event stream TTL in ms
_SET_POSITION: Final = (
    EMIT_FN
    + """
if redis.call('HGET', KEYS[1], 'status') ~= 'not_started' then return 0 end
local previous = redis.call('HGET', KEYS[1], 'queue_position')
redis.call('HSET', KEYS[1], 'queue_position', ARGV[1])
if previous ~= ARGV[1] then
  emit(KEYS[1], KEYS[2], KEYS[3], ARGV[3],
       {'event', 'progress', 'conversion_id', ARGV[2], 'stage', 'queued',
        'queue_position', ARGV[1]})
end
return 1
"""
)


async def _capacity(redis: Redis, queue: str) -> int:
    """The summed ``concurrency`` of the live workers serving `queue`."""
    total = 0
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN):
        queues, concurrency = await redis.hmget(key, ["queues", "concurrency"])
        if queues == queue and concurrency is not None:
            total += int(concurrency)
    return total


async def _in_flight(redis: Redis, queue: str) -> int:
    """Messages of `queue`'s stream the workers have not finished: ``pending + lag``."""
    stream = keys.queue_stream(queue)
    if not await redis.exists(stream):
        return 0
    for group in await redis.xinfo_groups(stream):
        if group["name"] != WORKERS_GROUP:
            continue
        lag = group.get("lag")
        # Redis cannot tell the lag after entries were deleted; count the whole stream then.
        unread = await redis.xlen(stream) if lag is None else int(lag)
        return int(group["pending"]) + unread
    return 0


async def free_slots(redis: Redis, queue: str) -> int:
    """How many more jobs `queue`'s live workers can take now (never below 0)."""
    return max(await _capacity(redis, queue) - await _in_flight(redis, queue), 0)


async def _load(redis: Redis, conv_id: str) -> ConversionRecord | None:
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    try:
        return ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"Conversion {conv_id} has a malformed record")
        return None


async def _job(redis: Redis, storage: Storage, conv: ConversionRecord) -> Job | None:
    """The next attempt of `conv` as a queue message; None when its source file is gone."""
    sha256 = await redis.hget(keys.file(conv.source_file), "sha256")
    if sha256 is None:
        return None
    return Job(
        conversion_id=conv.id,
        source=storage.path(str(sha256)),
        source_format=conv.source_format,  # a blob has no extension to detect text formats by
        target=conv.target,
        options=conv.options,
        out_dir=await asyncio.to_thread(storage.work_dir, conv.id),
        request_id=conv.request_id,
        attempt=conv.attempts + 1,
    )


async def _kick(broker: AsyncBroker, job: Job) -> None:
    await AsyncKicker(task_name=CONVERT_TASK, broker=broker, labels={}).kiq(
        job.model_dump(mode="json")
    )


async def _fail(redis: Redis, conv: ConversionRecord, error: StoredError) -> None:
    """Fail a queued conversion that cannot run: unpin, take it off its list, let it expire."""
    script_keys, argv = finish_args(
        conv, ConversionStatus.FAILED, worker=None, errors=[error], now=now_ms()
    )
    await redis.eval(FINISH, len(script_keys), *script_keys, *argv)


async def _advance(redis: Redis, queue: str, owner: str, conv_id: str | None) -> None:
    script_keys, argv = advance_args(queue, owner, conv_id)
    await redis.eval(ADVANCE, len(script_keys), *script_keys, *argv)


async def _step(redis: Redis, storage: Storage, broker: AsyncBroker, queue: str) -> bool | None:
    """Handle the head of the next session: True kicked, False skipped, None nothing waits."""
    owner = await redis.lindex(keys.pending_sessions(queue), 0)
    if owner is None:
        return None
    owner = str(owner)
    head = await redis.lindex(keys.pending(queue, owner), 0)
    conv_id = None if head is None else str(head)
    conv = None if conv_id is None else await _load(redis, conv_id)
    kicked = False
    if conv is not None and conv.status is ConversionStatus.NOT_STARTED:
        kicked = await _dispatch_one(redis, storage, broker, conv)
    await _advance(redis, queue, owner, conv_id)
    return kicked


async def _dispatch_one(
    redis: Redis, storage: Storage, broker: AsyncBroker, conv: ConversionRecord
) -> bool:
    """Kick `conv`'s next attempt: True kicked, False failed instead.

    A conversion whose job cannot be built or sent (a malformed record, a bad blob name) is
    failed, so one bad head never stops its queue. Redis and disk errors are not its fault, nor
    is a failed send (taskiq wraps any error from the broker in `SendTaskError`): they
    propagate, the head stays in place and the next tick tries again.
    """
    try:
        job = await _job(redis, storage, conv)
        if job is None:
            logger.error(f"Conversion {conv.id} lost its source file; failing it")
            await _fail(redis, conv, SOURCE_GONE)
            return False
        await _kick(broker, job)
    except RedisError, OSError, SendTaskError:
        raise
    except Exception:  # anything else is this conversion's own fault
        logger.exception(f"Conversion {conv.id} cannot be dispatched; failing it")
        await _fail(redis, conv, NOT_DISPATCHED)
        return False
    logger.info(f"Dispatched {conv.id} attempt {job.attempt} to {conv.queue}")
    return True


async def dispatch(
    redis: Redis, storage: Storage, brokers: Mapping[str, AsyncBroker], *, queue: str
) -> int:
    """Kick up to `free_slots` waiting jobs of `queue`, one per session in turn.

    A conversion that is gone or no longer ``not_started`` is passed over without a kick and
    without using up a slot; one whose source file is gone is failed. At most `MAX_SKIPS`
    are passed over per call. Returns the number of jobs kicked.
    """
    slots = await free_slots(redis, queue)
    broker = brokers[queue]
    kicked = skipped = 0
    while kicked < slots and skipped < MAX_SKIPS:
        match await _step(redis, storage, broker, queue):
            case None:
                break
            case True:
                kicked += 1
            case False:
                skipped += 1
    return kicked


async def write_positions(redis: Redis, *, queue: str, limit: int = 1000) -> None:
    """Store each waiting conversion's place in `queue` in ``conv:{id}.queue_position``.

    With `n` sessions in rotation, the `i`-th conversion of the session at index `r` starts
    at position ``i * n + r + 1``. Only the first `limit` positions are written.
    """
    sessions = [str(owner) for owner in await redis.lrange(keys.pending_sessions(queue), 0, -1)]
    n = len(sessions)
    ttl = session_ttl_ms()
    async with redis.pipeline(transaction=False) as pipe:
        for r, owner in enumerate(sessions[:limit]):
            pipe.lrange(keys.pending(queue, owner), 0, (limit - r - 1) // n)
        heads = await pipe.execute()
    async with redis.pipeline(transaction=False) as pipe:
        for r, conv_ids in enumerate(heads):
            for i, conv_id in enumerate(conv_ids):
                pipe.eval(
                    _SET_POSITION,
                    3,
                    keys.conv(str(conv_id)),
                    keys.conv_events(str(conv_id)),
                    keys.session_events(sessions[r]),
                    i * n + r + 1,
                    str(conv_id),
                    ttl,
                )
        await pipe.execute()
