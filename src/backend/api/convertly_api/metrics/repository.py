"""What ``/metrics`` reads from Redis: the ``metrics:*`` hashes and the live state of the queues."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.metrics import MetricName
from convertly_core.infra.queues import read_queues

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.queues import QueueState


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """Everything one scrape reports from Redis."""

    hashes: dict[MetricName, dict[str, str]]
    queues: list[QueueState]
    batches_open: int
    running: int
    leader: bool


async def read_snapshot(redis: Redis) -> MetricsSnapshot:
    """Read every metric hash and gauge; Redis errors propagate (the caller reports Redis down)."""
    names = list(MetricName)
    async with redis.pipeline(transaction=False) as pipe:
        for name in names:
            pipe.hgetall(keys.metrics(name))
        pipe.scard(keys.BATCHES_OPEN)
        pipe.zcard(keys.CONVS_RUNNING)
        pipe.exists(keys.SCHEDULER_LOCK)
        replies = await pipe.execute()
    *hashes, batches_open, running, leader = replies
    return MetricsSnapshot(
        hashes={
            name: {str(k): str(v) for k, v in h.items()}
            for name, h in zip(names, hashes, strict=True)
        },
        queues=await read_queues(redis),
        batches_open=int(batches_open),
        running=int(running),
        leader=bool(leader),
    )
