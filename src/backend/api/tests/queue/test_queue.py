"""GET /v1/queue: each queue's waiting and running jobs, workers, slots and timings."""

import asyncio
import json
from http import HTTPStatus

import pytest

from convertly_api.common.urls import API_V1
from convertly_core.infra import keys

QUEUE = f"{API_V1}/queue"


def test_queue_reports_each_queue(client, redis):
    async def seed():
        await redis.hset(
            keys.worker("w1"),
            mapping={"queue": "fast", "concurrency": 2, "current_jobs": json.dumps(["x", "y"])},
        )
        await redis.rpush(keys.pending("fast", "o"), "a", "b")
        await redis.rpush(keys.pending_sessions("fast"), "o")
        await redis.hset(
            keys.metrics("queue"), mapping={"fast|wait_ms": "3200", "fast|run_ms": "1400"}
        )

    asyncio.run(seed())
    response = client.get(QUEUE)

    assert response.status_code == HTTPStatus.OK
    assert "set-cookie" not in response.headers
    fast, slow = response.json()["queues"]
    assert fast == {
        "name": "fast",
        "waiting": 2,
        "running": 2,
        "workers": 1,
        "slots": 2,
        "average_wait_seconds": 3.2,
        "average_run_seconds": 1.4,
        "estimated_wait_seconds": 0.7,  # (2 ahead - 2 slots + 1) / 2 slots * 1.4 s
    }
    assert slow == {
        "name": "slow",
        "waiting": 0,
        "running": 0,
        "workers": 0,
        "slots": 0,
        "average_wait_seconds": None,
        "average_run_seconds": None,
        "estimated_wait_seconds": None,
    }


@pytest.mark.usefixtures("redis_down")
def test_queue_with_redis_down_is_503(client):
    assert client.get(QUEUE).status_code == HTTPStatus.SERVICE_UNAVAILABLE
