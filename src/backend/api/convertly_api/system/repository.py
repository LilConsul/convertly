"""What the system routes read from Redis: whether it answers and what the live workers offer.

What the workers offer (`worker_converters`, `Capabilities`) lives in core, shared with the
worker, and is re-exported here.
"""

from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from convertly_core.infra import keys
from convertly_core.infra.items import Capabilities, worker_converters

__all__ = ["Capabilities", "live_workers", "redis_answers", "worker_converters"]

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
