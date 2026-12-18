import asyncio
import json

import fakeredis
import pytest

from convertly_core.infra import keys, queues
from convertly_core.infra.queues import QueueState, estimate_wait_ms


@pytest.mark.parametrize(
    ("ahead", "capacity", "average", "expected"),
    [(5, 2, 1000, 2000), (1, 2, 1000, 0), (0, 1, 500, 0), (5, 0, 1000, None), (5, 2, None, None)],
)
def test_estimate_wait_ms(ahead, capacity, average, expected):
    assert estimate_wait_ms(ahead, capacity, average) == expected


def test_a_new_job_waits_behind_everything_waiting_and_in_flight():
    state = QueueState("fast", 3, 2, 2, 1, 2, 100.0, 1000.0)
    assert state.estimated_wait_ms == 2000


async def scenario():
    redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
    for owner, ids in (("o1", ["a", "b"]), ("o2", ["c"])):
        await redis.rpush(keys.pending("fast", owner), *ids)
        await redis.rpush(keys.pending_sessions("fast"), owner)
    for worker, queue, concurrency, jobs in (
        ("w1", "fast", 2, ["x"]),
        ("w2", "fast", 1, []),
        ("w3", "slow", 1, ["y"]),
    ):
        await redis.hset(
            keys.worker(worker),
            mapping={"queue": queue, "concurrency": concurrency, "current_jobs": json.dumps(jobs)},
        )
    await redis.hset(keys.metrics("queue"), mapping={"fast|wait_ms": "250", "fast|run_ms": "900"})
    return await queues.read_queues(redis)


def test_read_queues_counts_every_queue():
    fast, slow = asyncio.run(scenario())

    assert fast == QueueState(
        name="fast",
        waiting=3,
        in_flight=0,
        running=1,
        workers=2,
        capacity=3,
        average_wait_ms=250.0,
        average_run_ms=900.0,
    )
    assert slow == QueueState("slow", 0, 0, 1, 1, 1, None, None)
