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


type Capabilities = dict[str, set[str] | None]
"""Queue -> the converters its live workers can run, or None when that is unknown.

A queue missing from the map has no live worker. None means a live worker on it publishes no
``converters`` (an older one during a rollout), so it may run anything.
"""


async def worker_converters(redis: Redis) -> Capabilities:
    """What the live workers of each queue can run (``worker:{id}.converters``).

    A worker without a readable field is unknown, not "capable of nothing": its queue becomes
    None, whatever its other workers publish. Redis errors propagate: the caller answers
    ``503``.
    """
    capable: Capabilities = {}
    # SCAN walks the whole keyspace; a large COUNT keeps this to a few round trips.
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        queue, raw = await redis.hmget(key, ["queues", "converters"])
        if queue is None:  # expired since SCAN
            continue
        listed = _converter_names(raw)
        known = capable.setdefault(str(queue), set())
        if listed is None or known is None:
            capable[str(queue)] = None
        else:
            known.update(listed)
    return capable


def _converter_names(raw: str | bytes | None) -> list[str] | None:
    """The names in a ``converters`` field; None when it is missing or unreadable."""
    if raw is None:
        return None
    try:
        listed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(listed, list):
        return None
    return [name for name in listed if isinstance(name, str)]
