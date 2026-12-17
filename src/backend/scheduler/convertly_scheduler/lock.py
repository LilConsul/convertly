"""The ``scheduler:lock`` key: one scheduler runs at a time, a second copy waits.

The value is the holder id, so only the holder can renew or release the lock.
"""

from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_scheduler.functions import RELEASE_LOCK, RENEW_LOCK

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def acquire(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Take the lock if nobody holds it; True when `holder` now does."""
    return bool(await redis.set(keys.SCHEDULER_LOCK, holder, nx=True, px=ttl_ms))


async def renew(redis: Redis, holder: str, *, ttl_ms: int) -> bool:
    """Extend the lock's TTL; False when `holder` no longer holds it."""
    return bool(await call(redis, RENEW_LOCK, [keys.SCHEDULER_LOCK], [holder, str(ttl_ms)]))


async def release(redis: Redis, holder: str) -> None:
    """Give the lock up, unless another holder has taken it."""
    await call(redis, RELEASE_LOCK, [keys.SCHEDULER_LOCK], [holder])
