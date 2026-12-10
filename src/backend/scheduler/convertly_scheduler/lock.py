"""The ``scheduler:lock`` key: one scheduler runs at a time, a second copy waits.

The value is the holder id, so only the holder can renew or release the lock.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.scripts import load_lua

if TYPE_CHECKING:
    from redis.asyncio import Redis

# PEXPIRE the lock only if the caller still holds it.
_RENEW: Final = load_lua("convertly_scheduler", "renew_lock.lua")

# DEL the lock only if the caller still holds it.
_RELEASE: Final = load_lua("convertly_scheduler", "release_lock.lua")


async def acquire(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Take the lock if nobody holds it; True when `holder` now does."""
    return bool(await redis.set(keys.SCHEDULER_LOCK, holder, nx=True, px=ttl_ms))


async def renew(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Extend the lock's TTL; False when `holder` no longer holds it."""
    return bool(await redis.eval(_RENEW, 1, keys.SCHEDULER_LOCK, holder, ttl_ms))


async def release(redis: Redis, holder: str) -> None:
    """Give the lock up, unless another holder has taken it."""
    await redis.eval(_RELEASE, 1, keys.SCHEDULER_LOCK, holder)
