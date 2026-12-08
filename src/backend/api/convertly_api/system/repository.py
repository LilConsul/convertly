"""What the system routes read from Redis: whether it answers and what the live workers offer."""

import json
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from convertly_core.infra import keys

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def redis_answers(redis: Redis) -> bool:
    try:
        return bool(await redis.ping())
    except RedisError, OSError:
        return False


async def live_workers(redis: Redis) -> int:
    """Workers whose heartbeat key (``worker:{id}``) has not expired."""
    try:
        return len([key async for key in redis.scan_iter(match=keys.WORKER_PATTERN)])
    except RedisError, OSError:
        return 0


async def worker_converters(redis: Redis) -> dict[str, set[str]]:
    """Queue -> names of the converters its live workers can run (``worker:{id}.converters``).

    A worker without the field (or with a bad one) still counts on its queue, with nothing.
    Redis errors propagate: the caller answers ``503``.
    """
    capable: dict[str, set[str]] = {}
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN):
        queue, raw = await redis.hmget(key, ["queues", "converters"])
        if queue is None:  # the key expired between SCAN and HMGET
            continue
        names = capable.setdefault(str(queue), set())
        if raw is None:
            continue
        try:
            listed = json.loads(raw)
        except ValueError:
            continue
        if isinstance(listed, list):
            names.update(n for n in listed if isinstance(n, str))
    return capable
