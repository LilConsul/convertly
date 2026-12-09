"""Session records in Redis: ``session:{owner}``, a hash with a sliding TTL."""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.scripts import load_lua

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Renew a session if it exists: 1 renewed, 0 gone.
_TOUCH: Final = load_lua("convertly_api.sessions", "touch.lua")


async def create(redis: Redis, owner: str, *, now: int, ttl_ms: int) -> None:
    key = keys.session(owner)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, mapping={"created_at": now, "last_seen": now})
        pipe.pexpire(key, ttl_ms)
        await pipe.execute()


async def touch(redis: Redis, owner: str, *, now: int, ttl_ms: int) -> bool:
    """Renew the session; False when it has expired or never existed."""
    return bool(await redis.eval(_TOUCH, 1, keys.session(owner), str(now), str(ttl_ms)))
