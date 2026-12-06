import asyncio

from convertly_core.infra import keys
from convertly_scheduler import lock
from convertly_scheduler.loop import Periodic, run


class Counter:
    def __init__(self):
        self.count = 0

    async def __call__(self):
        self.count += 1


async def until(predicate):
    async with asyncio.timeout(1.0):
        while not predicate():  # noqa: ASYNC110 - polling a plain counter
            await asyncio.sleep(0.005)


def test_second_loop_waits_for_the_lock(redis, settings):
    async def scenario():
        one, two = Counter(), Counter()
        stop = asyncio.Event()
        first = asyncio.create_task(
            run(redis, jobs=[Periodic("one", 0, one)], holder="a", stop=stop, settings=settings)
        )
        await until(lambda: one.count > 0)
        second = asyncio.create_task(
            run(redis, jobs=[Periodic("two", 0, two)], holder="b", stop=stop, settings=settings)
        )
        await until(lambda: one.count >= 5)  # several ticks pass; b never gets the lock
        waiting = two.count
        stop.set()
        await asyncio.gather(first, second)
        return waiting, await redis.get(keys.SCHEDULER_LOCK)

    waiting, left = asyncio.run(scenario())
    assert waiting == 0
    assert left is None  # the holder released the lock on stop


def test_lost_lock_stops_the_loop(redis, settings):
    async def scenario():
        counter = Counter()
        stop = asyncio.Event()
        task = asyncio.create_task(
            run(redis, jobs=[Periodic("c", 0, counter)], holder="a", stop=stop, settings=settings)
        )
        await until(lambda: counter.count > 0)
        # Another scheduler takes over: ours must stop running jobs.
        await redis.set(keys.SCHEDULER_LOCK, "other")
        await asyncio.sleep(0.1)
        frozen = counter.count
        await asyncio.sleep(0.1)
        still_frozen = counter.count == frozen
        # The other one goes away: ours re-acquires and resumes.
        await redis.delete(keys.SCHEDULER_LOCK)
        await until(lambda: counter.count > frozen)
        stop.set()
        await task
        return still_frozen

    assert asyncio.run(scenario()) is True


def test_a_failing_job_does_not_stop_the_others(redis, settings):
    async def boom():
        raise RuntimeError("boom")

    async def scenario():
        counter = Counter()
        stop = asyncio.Event()
        task = asyncio.create_task(
            run(
                redis,
                jobs=[Periodic("bad", 0, boom), Periodic("good", 0, counter)],
                holder="a",
                stop=stop,
                settings=settings,
            )
        )
        await until(lambda: counter.count >= 3)
        stop.set()
        await task
        return counter.count

    assert asyncio.run(scenario()) >= 3


def test_a_job_runs_only_when_due(redis, settings):
    async def scenario():
        counter, ticks = Counter(), Counter()
        stop = asyncio.Event()
        task = asyncio.create_task(
            run(
                redis,
                jobs=[Periodic("slow", 60, counter), Periodic("tick", 0, ticks)],
                holder="a",
                stop=stop,
                settings=settings,
            )
        )
        await until(lambda: ticks.count >= 5)
        stop.set()
        await task
        return counter.count

    assert asyncio.run(scenario()) == 1


def test_stop_releases_the_lock_while_waiting(redis, settings):
    async def scenario():
        await lock.acquire(redis, "other", ttl_ms=5000)
        stop = asyncio.Event()
        task = asyncio.create_task(run(redis, jobs=[], holder="a", stop=stop, settings=settings))
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 1)
        return await redis.get(keys.SCHEDULER_LOCK)

    assert asyncio.run(scenario()) == "other"
