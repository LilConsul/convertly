"""What the system routes read from Redis: whether it answers and what the live workers offer."""

import json
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError

from convertly_core.infra import keys

SCAN_COUNT: Final = 1000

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

    A worker without the field (an older one during a rollout) is unknown, not "capable of
    nothing", and is left out: with only such workers the result is empty and submits queue as
    they did before workers reported converters. Redis errors propagate: the caller answers
    ``503``.
    """
    capable: dict[str, set[str]] = {}
    # SCAN walks the whole keyspace; a large COUNT keeps this to a few round trips.
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        queue, raw = await redis.hmget(key, ["queues", "converters"])
        if queue is None or raw is None:  # expired since SCAN, or an older worker
            continue
        try:
            listed = json.loads(raw)
        except ValueError:
            continue
        if isinstance(listed, list):
            names = capable.setdefault(str(queue), set())
            names.update(n for n in listed if isinstance(n, str))
    return capable
