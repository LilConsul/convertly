"""Session records in Redis: ``session:{owner}``, a hash with a sliding TTL."""

from typing import TYPE_CHECKING

from convertly_api.functions import TOUCH
from convertly_core.infra import keys

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def create(redis: Redis, owner: str, *, now: int, ttl_ms: int) -> None:
    key = keys.session(owner)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, mapping={"created_at": now, "last_seen": now})
        pipe.pexpire(key, ttl_ms)
        await pipe.execute()


async def touch(redis: Redis, owner: str, *, now: int, ttl_ms: int) -> bool:
    """Renew the session; False when it has expired or never existed."""
    return await TOUCH(redis, owner, now=now, ttl_ms=ttl_ms)
