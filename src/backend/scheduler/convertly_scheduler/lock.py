"""The ``scheduler:lock`` key: one scheduler runs at a time, a second copy waits.

The value is the holder id, so only the holder can renew or release the lock.
"""

from typing import TYPE_CHECKING

from redis.exceptions import WatchError

from convertly_core.infra import keys

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def acquire(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Take the lock if nobody holds it; True when `holder` now does."""
    return bool(await redis.set(keys.SCHEDULER_LOCK, holder, nx=True, px=ttl_ms))


async def renew(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Extend the lock's TTL; False when `holder` no longer holds it."""
    async with redis.pipeline() as pipe:
        while True:
            try:
                await pipe.watch(keys.SCHEDULER_LOCK)
                if await pipe.get(keys.SCHEDULER_LOCK) != holder:
                    return False
                pipe.multi()
                pipe.pexpire(keys.SCHEDULER_LOCK, ttl_ms)
                return bool((await pipe.execute())[0])
            except WatchError:
                continue


async def release(redis: Redis, holder: str) -> None:
    """Give the lock up, unless another holder has taken it."""
    async with redis.pipeline() as pipe:
        while True:
            try:
                await pipe.watch(keys.SCHEDULER_LOCK)
                if await pipe.get(keys.SCHEDULER_LOCK) != holder:
                    return
                pipe.multi()
                pipe.delete(keys.SCHEDULER_LOCK)
                await pipe.execute()
            except WatchError:
                continue
            else:
                return
