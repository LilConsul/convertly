"""The live state of each queue, for the scheduler's dispatch and estimates and the API's reads.

A queue's jobs wait in the pending lists (``pending:{queue}:{owner}``, one per session in
``pending:{queue}:sessions``) until the scheduler kicks them into the queue's stream, where they
are in flight until a worker finishes them. Its capacity is the summed ``concurrency`` of the live
workers serving it (``worker:{id}``). The moving averages come from ``metrics:queue``
(`convertly_core.infra.metrics`). Takes the caller's client: no Redis import at run time.
"""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.items import SCAN_COUNT
from convertly_core.infra.metrics import MetricName, field

if TYPE_CHECKING:
    from redis.asyncio import Redis

# The worker's `WORKER_QUEUE` values.
QUEUES: Final = ("fast", "slow")
# The consumer group the workers read the queue streams through.
WORKERS_GROUP: Final = "workers"


@dataclass(frozen=True, slots=True)
class Workers:
    """The live workers of one queue: how many, their slots, and the jobs they run now."""

    count: int = 0
    capacity: int = 0
    running: int = 0


@dataclass(frozen=True, slots=True)
class QueueState:
    """One queue as it is now; the averages are None before the first sample."""

    name: str
    waiting: int
    in_flight: int
    running: int
    workers: int
    capacity: int
    average_wait_ms: float | None
    average_run_ms: float | None

    @property
    def estimated_wait_ms(self) -> float | None:
        """How long a job submitted now waits: everything waiting or in flight is ahead of it."""
        return estimate_wait_ms(self.in_flight + self.waiting, self.capacity, self.average_run_ms)


def estimate_wait_ms(ahead: int, capacity: int, average_run_ms: float | None) -> float | None:
    """How long a job with `ahead` jobs in front of it waits, None when that cannot be told.

    It starts once ``ahead - capacity + 1`` of them finished, and `capacity` slots finish one job
    per `average_run_ms` each. None without live capacity or before the first run-time sample.
    """
    if capacity <= 0 or average_run_ms is None:
        return None
    return max(0, ahead - capacity + 1) / capacity * average_run_ms


def _number(value: object) -> int:
    try:
        return int(str(value))
    except ValueError:
        return 0


def _jobs(value: object) -> int:
    try:
        jobs = json.loads(str(value))
    except ValueError:
        return 0
    return len(jobs) if isinstance(jobs, list) else 0


async def live_workers(redis: Redis) -> dict[str, Workers]:
    """The live workers of every queue, from one SCAN of ``worker:*``."""
    found: dict[str, Workers] = {}
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        queue, concurrency, current = await redis.hmget(
            key, ["queue", "concurrency", "current_jobs"]
        )
        if queue is None:  # expired since the SCAN
            continue
        seen = found.get(str(queue), Workers())
        found[str(queue)] = Workers(
            count=seen.count + 1,
            capacity=seen.capacity + _number(concurrency),
            running=seen.running + (0 if current is None else _jobs(current)),
        )
    return found


async def capacity(redis: Redis, queue: str) -> int:
    """The summed ``concurrency`` of the live workers serving `queue`."""
    return (await live_workers(redis)).get(queue, Workers()).capacity


async def in_flight(redis: Redis, queue: str) -> int:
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


async def waiting(redis: Redis, queue: str) -> int:
    """The jobs of `queue` still in the sessions' pending lists."""
    owners = await redis.lrange(keys.pending_sessions(queue), 0, -1)
    async with redis.pipeline(transaction=False) as pipe:
        for owner in owners:
            pipe.llen(keys.pending(queue, str(owner)))
        lengths = await pipe.execute()
    return sum(int(n) for n in lengths)


async def averages(redis: Redis, queue: str) -> tuple[float | None, float | None]:
    """`queue`'s moving average wait and run time in ms, None before the first sample."""
    wait, run = await redis.hmget(
        keys.metrics(MetricName.QUEUE), [field(queue, "wait_ms"), field(queue, "run_ms")]
    )
    return (
        None if wait is None else float(wait),
        None if run is None else float(run),
    )


async def read_queue(
    redis: Redis, queue: str, workers: dict[str, Workers] | None = None
) -> QueueState:
    """`queue` as it is now; `workers` is `live_workers` when the caller read it already."""
    if workers is None:
        workers = await live_workers(redis)
    served = workers.get(queue, Workers())
    average_wait, average_run = await averages(redis, queue)
    return QueueState(
        name=queue,
        waiting=await waiting(redis, queue),
        in_flight=await in_flight(redis, queue),
        running=served.running,
        workers=served.count,
        capacity=served.capacity,
        average_wait_ms=average_wait,
        average_run_ms=average_run,
    )


async def read_queues(redis: Redis) -> list[QueueState]:
    """Every queue as it is now, in the order of `QUEUES`."""
    workers = await live_workers(redis)
    return [await read_queue(redis, queue, workers) for queue in QUEUES]
