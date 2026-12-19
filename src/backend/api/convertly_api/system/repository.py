"""What the system routes read from Redis: whether it answers and how many workers live per queue.

What the workers offer (`worker_converters`) lives in `convertly_core.infra.items`.
"""

from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from convertly_core.infra import keys
from convertly_core.infra.items import SCAN_COUNT

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def redis_answers(redis: Redis) -> bool:
    try:
        return bool(await redis.ping())
    except RedisError, OSError:
        return False


async def live_workers_by_queue(redis: Redis) -> dict[str, int]:
    """Live workers per queue: workers whose heartbeat key (``worker:{id}``) has not expired."""
    counts: dict[str, int] = {}
    try:
        async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
            queue = await redis.hget(key, "queue")
            if queue is None:  # expired since the SCAN
                continue
            name = queue.decode() if isinstance(queue, bytes) else queue
            counts[name] = counts.get(name, 0) + 1
    except RedisError, OSError:
        return {}
    return counts
