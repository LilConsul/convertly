import asyncio

from convertly_core.infra import keys
from convertly_scheduler import lock


def test_only_one_holder_gets_the_lock(redis):
    async def scenario():
        first = await lock.acquire(redis, "a", ttl_ms=5000)
        second = await lock.acquire(redis, "b", ttl_ms=5000)
        return first, second, await redis.get(keys.SCHEDULER_LOCK)

    assert asyncio.run(scenario()) == (True, False, "a")


def test_renew_fails_for_another_holder(redis):
    async def scenario():
        await lock.acquire(redis, "a", ttl_ms=5000)
        return await lock.renew(redis, "b", ttl_ms=5000), await lock.renew(redis, "a", ttl_ms=5000)

    assert asyncio.run(scenario()) == (False, True)


def test_renew_fails_when_the_lock_is_gone(redis):
    assert asyncio.run(lock.renew(redis, "a", ttl_ms=5000)) is False


def test_release_only_deletes_own_lock(redis):
    async def scenario():
        await lock.acquire(redis, "a", ttl_ms=5000)
        await lock.release(redis, "b")
        kept = await redis.get(keys.SCHEDULER_LOCK)
        await lock.release(redis, "a")
        return kept, await redis.get(keys.SCHEDULER_LOCK)

    assert asyncio.run(scenario()) == ("a", None)
