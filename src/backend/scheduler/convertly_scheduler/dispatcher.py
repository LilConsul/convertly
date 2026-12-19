"""Fair dispatch: hand queued conversions to the workers round-robin across sessions.

Each queue has a list of sessions with waiting work (``pending:{queue}:sessions``) and one
pending list per session (``pending:{queue}:{owner}``). Every tick the scheduler fills the
queue's free worker slots by taking the head of the first session's list, kicking its `Job`
into the queue's stream and moving the session to the back, so one session with many jobs
cannot starve the others.

The order is peek, kick, then advance (`functions.ADVANCE`): a scheduler that dies after the
kick kicks the same attempt again next time, and the worker's `START` skips the copy.
"""

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError
from taskiq.exceptions import SendTaskError
from taskiq.kicker import AsyncKicker

from convertly_core.engine.jobs import CONVERT_TASK, Job
from convertly_core.errors import ErrorCode
from convertly_core.infra import keys, queues
from convertly_core.infra.functions.conversions import FINISH, SET_POSITION, set_position_args
from convertly_core.infra.functions.loader import call_many
from convertly_core.infra.logs import conversion_id, request_id
from convertly_core.infra.metrics import MetricName
from convertly_core.infra.queues import estimate_wait_ms
from convertly_core.infra.reads import load_conversion
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    StoredError,
    now_ms,
)
from convertly_scheduler.functions import ADVANCE

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from redis.asyncio import Redis
    from taskiq import AsyncBroker

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# Conversions skipped (gone, cancelled) in one dispatch beyond the free slots, so a long run of
# dead entries is worked off over a few ticks instead of holding one tick forever.
MAX_SKIPS: Final = 100
SOURCE_GONE: Final = StoredError(
    code=ErrorCode.CONVERSION_FAILED, message="The source file of this conversion is gone."
)
NOT_DISPATCHED: Final = StoredError(
    code=ErrorCode.CONVERSION_FAILED, message="This conversion could not be queued."
)


async def free_slots(redis: Redis, queue: str) -> int:
    """How many more jobs `queue`'s live workers can take now (never below 0)."""
    return max(await queues.capacity(redis, queue) - await queues.in_flight(redis, queue), 0)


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


async def fail_waiting(redis: Redis, conv: ConversionRecord, error: StoredError) -> bool:
    """Fail a queued conversion that cannot run: unpin, take it off its list, let it expire.

    False when it is no longer ``not_started`` (a worker started it, or it finished): untouched.
    """
    return await FINISH(
        redis,
        conv,
        ConversionStatus.FAILED,
        worker=None,
        errors=[error],
        now=now_ms(),
        required_status=ConversionStatus.NOT_STARTED,  # never fail one a worker has started
    )


async def _advance(redis: Redis, queue: str, owner: str, conv_id: str | None) -> None:
    await ADVANCE(redis, queue, owner, conv_id)


async def _step(redis: Redis, storage: Storage, broker: AsyncBroker, queue: str) -> bool | None:
    """Handle the head of the next session: True kicked, False skipped, None nothing waits."""
    owner = await redis.lindex(keys.pending_sessions(queue), 0)
    if owner is None:
        return None
    owner = str(owner)
    head = await redis.lindex(keys.pending(queue, owner), 0)
    conv_id = None if head is None else str(head)
    conv = None if conv_id is None else await load_conversion(redis, conv_id)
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
    with logged_as(conv):
        return await _dispatch_logged(redis, storage, broker, conv)


@contextlib.contextmanager
def logged_as(conv: ConversionRecord) -> Generator[None]:
    """Log as the request that submitted `conv`, so its dispatch joins that request's lines."""
    tokens = request_id.set(conv.request_id), conversion_id.set(conv.id)
    try:
        yield
    finally:
        conversion_id.reset(tokens[1])
        request_id.reset(tokens[0])


async def _dispatch_logged(
    redis: Redis, storage: Storage, broker: AsyncBroker, conv: ConversionRecord
) -> bool:
    try:
        job = await _job(redis, storage, conv)
        if job is None:
            logger.error(f"Conversion {conv.id} lost its source file; failing it")
            await fail_waiting(redis, conv, SOURCE_GONE)
            return False
        await _kick(broker, job)
    except RedisError, OSError, SendTaskError:
        raise
    except Exception:  # anything else is this conversion's own fault
        logger.exception(f"Conversion {conv.id} cannot be dispatched; failing it")
        await fail_waiting(redis, conv, NOT_DISPATCHED)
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
    if kicked:
        await redis.hincrby(keys.metrics(MetricName.DISPATCHED), queue, kicked)
    return kicked


async def write_positions(redis: Redis, *, queue: str, limit: int = 1000) -> None:
    """Store each waiting conversion's place in `queue` and when it should start.

    With `n` sessions in rotation, the `i`-th conversion of the session at index `r` starts
    at position ``i * n + r + 1`` (``conv:{id}.queue_position``). The one at position `p` has
    the jobs in flight and ``p - 1`` waiting ones ahead of it (`estimate_wait_ms`; its
    ``estimated_start`` is None when that cannot be told). Only the first `limit` are written.
    """
    state = await queues.read_queue(redis, queue)
    now = now_ms()

    def estimate(position: int) -> int | None:
        wait = estimate_wait_ms(
            state.in_flight + position - 1, state.capacity, state.average_run_ms
        )
        return None if wait is None else now + round(wait)

    sessions = [str(owner) for owner in await redis.lrange(keys.pending_sessions(queue), 0, -1)]
    n = len(sessions)
    async with redis.pipeline(transaction=False) as pipe:
        for r, owner in enumerate(sessions[:limit]):
            pipe.lrange(keys.pending(queue, owner), 0, (limit - r - 1) // n)
        heads = await pipe.execute()
    # Setting a position twice changes nothing, so `call_many` may run them all again.
    await call_many(
        redis,
        SET_POSITION,
        (
            set_position_args(
                str(conv_id),
                sessions[r],
                position=i * n + r + 1,
                estimated_start=estimate(i * n + r + 1),
            )
            for r, conv_ids in enumerate(heads)
            for i, conv_id in enumerate(conv_ids)
        ),
    )
