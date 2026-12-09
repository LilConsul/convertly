"""The ``scheduler:lock`` key: one scheduler runs at a time, a second copy waits.

The value is the holder id, so only the holder can renew or release the lock.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys

if TYPE_CHECKING:
    from redis.asyncio import Redis

# PEXPIRE only if the lock still belongs to the caller (KEYS[1] lock, ARGV[1] holder, ARGV[2] ttl).
_RENEW: Final = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

# DEL only if the lock still belongs to the caller (KEYS[1] lock, ARGV[1] holder).
_RELEASE: Final = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def acquire(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Take the lock if nobody holds it; True when `holder` now does."""
    return bool(await redis.set(keys.SCHEDULER_LOCK, holder, nx=True, px=ttl_ms))


async def renew(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Extend the lock's TTL; False when `holder` no longer holds it."""
    return bool(await redis.eval(_RENEW, 1, keys.SCHEDULER_LOCK, holder, ttl_ms))


async def release(redis: Redis, holder: str) -> None:
    """Give the lock up, unless another holder has taken it."""
    await redis.eval(_RELEASE, 1, keys.SCHEDULER_LOCK, holder)
