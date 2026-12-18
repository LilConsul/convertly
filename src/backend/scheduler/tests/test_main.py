import asyncio

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from taskiq import InMemoryBroker
from taskiq.exceptions import SendTaskError

from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.records import ConversionRecord, ConversionStatus
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import settings
from convertly_scheduler import dispatcher, main
from convertly_scheduler.dispatcher import WORKERS_GROUP
from convertly_scheduler.main import (
    batches_job,
    cleanup_job,
    dispatch_job,
    reconcile_job,
    recover_job,
)


def test_dispatch_job_kicks_then_places_the_rest(redis, tmp_path):
    kicked: list[str] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, object]) -> None:
        kicked.append(str(payload["conversion_id"]))

    async def scenario():
        await redis.hset(keys.file("src"), mapping={"sha256": "c" * 64})
        await redis.hset(keys.worker("w1"), mapping={"queue": "fast", "concurrency": 1})
        for conv_id in ("a1", "a2"):
            conv = ConversionRecord(
                id=conv_id,
                owner="a",
                source_file="src",
                source_format="png",
                target="jpg",
                converter="image",
                status=ConversionStatus.NOT_STARTED,
                queue="fast",
                created_at=1,
                expires_at=2,
            )
            await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
            await redis.rpush(keys.pending("fast", "a"), conv_id)
        await redis.rpush(keys.pending_sessions("fast"), "a")
        job = dispatch_job(redis, LocalStorage(tmp_path), {"fast": broker})
        await job.run()
        return await redis.hget(keys.conv("a2"), "queue_position")

    assert asyncio.run(scenario()) == "1"
    assert kicked == ["a1"]


def test_recover_job_runs_every_cleanup_interval(redis):
    job = recover_job(redis)

    assert job.name == "recover"
    assert job.every_seconds == settings.cleanup_interval_seconds
    assert asyncio.run(job.run()) is None


def test_cleanup_job_runs_every_cleanup_interval(redis, tmp_path):
    job = cleanup_job(redis, LocalStorage(tmp_path))

    assert job.name == "cleanup"
    assert job.every_seconds == settings.cleanup_interval_seconds
    assert asyncio.run(job.run()) is None


def test_reconcile_job_runs_every_reconcile_interval(redis, tmp_path):
    job = reconcile_job(redis, LocalStorage(tmp_path))

    assert job.name == "reconcile"
    assert job.every_seconds == settings.reconcile_interval_seconds
    assert asyncio.run(job.run()) is None


def test_recover_job_removes_dead_stream_consumers(redis):
    async def scenario():
        await redis.xgroup_create(keys.QUEUE_FAST, WORKERS_GROUP, id="0", mkstream=True)
        await redis.xadd(keys.QUEUE_FAST, {"data": "{}"})
        await redis.xreadgroup(WORKERS_GROUP, "dead", {keys.QUEUE_FAST: ">"}, count=1)
        await recover_job(redis).run()
        return await redis.xinfo_consumers(keys.QUEUE_FAST, WORKERS_GROUP)

    assert asyncio.run(scenario()) == []


def test_dispatch_job_runs_every_queue_when_one_fails(redis, tmp_path, monkeypatch):
    dispatched: list[str] = []

    async def fake_dispatch(_redis, _storage, _brokers, *, queue):
        if queue == "fast":
            raise RedisConnectionError("connection reset")
        dispatched.append(queue)
        return 0

    monkeypatch.setattr(dispatcher, "dispatch", fake_dispatch)
    brokers = {"fast": InMemoryBroker(), "slow": InMemoryBroker()}
    job = dispatch_job(redis, LocalStorage(tmp_path), brokers)

    asyncio.run(job.run())

    assert dispatched == ["slow"]


def test_dispatch_job_runs_every_queue_when_a_send_fails(redis, tmp_path, monkeypatch):
    dispatched: list[str] = []

    async def fake_dispatch(_redis, _storage, _brokers, *, queue):
        if queue == "fast":
            raise SendTaskError
        dispatched.append(queue)
        return 0

    monkeypatch.setattr(dispatcher, "dispatch", fake_dispatch)
    brokers = {"fast": InMemoryBroker(), "slow": InMemoryBroker()}

    asyncio.run(dispatch_job(redis, LocalStorage(tmp_path), brokers).run())

    assert dispatched == ["slow"]


def test_batches_job_runs_every_tick(redis):
    job = batches_job(redis, InMemoryBroker())

    assert job.name == "batches"
    assert job.every_seconds == settings.scheduler_tick_seconds
    assert asyncio.run(job.run()) is None


def test_main_loads_the_library_first(monkeypatch, redis):
    loaded = []

    class LoadedError(Exception):  # stops the scheduler right after loading
        pass

    async def record(_redis, *libraries):
        loaded.extend(library.name for library in libraries)
        raise LoadedError

    monkeypatch.setattr(main, "redis_client", lambda _config: redis)
    monkeypatch.setattr(main, "load_at_startup", record)

    with pytest.raises(LoadedError):
        asyncio.run(main._main())

    assert loaded == [LIBRARY.name]
