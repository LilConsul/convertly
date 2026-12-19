import asyncio
import json

import pytest
from taskiq import TaskiqState
from taskiq.acks import AcknowledgeType
from taskiq_redis import RedisStreamBroker

from convertly_core.engine.jobs import CONVERT_TASK, UNPACK_TASK
from convertly_core.framework import Module, registry
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.records import now_ms
from convertly_core.settings import Settings
from convertly_worker import app, heartbeat, main


def test_broker_reads_the_fast_stream_with_acks():
    assert isinstance(app.broker, RedisStreamBroker)
    assert app.broker.queue_name == "queue:fast"
    assert app.broker.find_task(CONVERT_TASK) is not None
    assert app.broker.find_task(UNPACK_TASK) is not None


def test_the_autoclaim_lock_expires_so_a_killed_worker_cannot_stall_the_others():
    assert app.broker.unacknowledged_lock_timeout == app.settings.autoclaim_lock_seconds


def test_the_autoclaim_lock_ttl_is_a_setting():
    broker = app.make_broker(
        Settings(_env_file=None, worker_queue="fast", autoclaim_lock_seconds=7), worker_id="w"
    )
    assert broker.unacknowledged_lock_timeout == 7


def test_consumer_group_starts_at_the_beginning_of_the_stream():
    # The API can queue jobs before any worker has created the group. A group created
    # at "$" (taskiq-redis's default) would skip them forever.
    assert app.broker.consumer_id == "0"


def test_heartbeat_registers_the_worker_with_a_short_ttl(redis, settings):
    before = now_ms()
    asyncio.run(heartbeat.beat(redis, "w1", settings=settings, started_at=123))

    fields = asyncio.run(redis.hgetall("worker:w1"))
    beat_at = int(fields.pop("beat_at"))
    assert fields == {
        "queue": "fast",
        "concurrency": "2",
        "current_jobs": "[]",
        "started_at": "123",
        "converters": json.dumps(registry.available_names()),
        "functions": LIBRARY.name,
    }
    assert before <= beat_at <= now_ms()
    ttl = asyncio.run(redis.ttl("worker:w1"))
    assert 0 < ttl <= 3 * settings.worker_heartbeat_seconds


def test_heartbeat_lists_only_converters_this_worker_can_run(redis, settings, monkeypatch):
    monkeypatch.setattr(
        registry.find("png", "jpg"), "requires", (Module("no_such_module_xyz", extra="x"),)
    )
    asyncio.run(heartbeat.beat(redis, "w1", settings=settings, started_at=1))
    assert "image" not in json.loads(asyncio.run(redis.hget("worker:w1", "converters")))


def test_heartbeat_lists_current_jobs(redis, settings, monkeypatch):
    monkeypatch.setattr(heartbeat, "CURRENT_JOBS", {"c2", "c1"})

    asyncio.run(heartbeat.beat(redis, "w1", settings=settings, started_at=1))

    assert json.loads(asyncio.run(redis.hget("worker:w1", "current_jobs"))) == ["c1", "c2"]


def test_heartbeat_loop_beats_until_cancelled(redis, settings):
    async def scenario():
        task = asyncio.create_task(heartbeat.run(redis, "w2", settings=settings))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return await redis.exists("worker:w2")

    assert asyncio.run(scenario()) == 1


def test_run_starts_taskiq_with_acks_after_execution(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "run_worker", lambda args: calls.append(args) or 0)

    assert main.run() == 0

    [args] = calls
    assert args.broker == "convertly_worker.app:broker"
    assert args.ack_type is AcknowledgeType.WHEN_EXECUTED
    assert args.workers == 1


def test_broker_trims_the_stream_like_the_api():
    assert app.broker.maxlen == app.settings.queue_maxlen


def test_redis_client_gives_up_after_the_timeout():
    client = app.redis_client(Settings(_env_file=None, redis_timeout_seconds=2))

    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == 2
    assert kwargs["socket_connect_timeout"] == 2


def test_worker_serves_the_configured_queue(redis):
    config = Settings(_env_file=None, worker_queue="slow")

    broker = app.make_broker(config, worker_id="w3")
    asyncio.run(heartbeat.beat(redis, "w3", settings=config, started_at=1))

    assert broker.queue_name == "queue:slow"
    assert asyncio.run(redis.hget("worker:w3", "queue")) == "slow"


def test_worker_waits_for_running_tasks_on_shutdown(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "run_worker", lambda args: calls.append(args) or 0)

    main.run()

    [args] = calls
    assert args.wait_tasks_timeout == 300


def test_broker_reads_one_message_at_a_time():
    # A batch would hold jobs a busy worker cannot start yet while idle workers wait.
    assert app.make_broker(Settings(_env_file=None), worker_id="w4").count == 1


def test_stream_consumer_is_named_after_the_heartbeat_worker(monkeypatch):
    # The scheduler matches stream consumers to worker:{id} keys to clean up dead ones.
    async def no_heartbeat(*_args, **_kwargs):
        return None

    monkeypatch.setattr(heartbeat, "run", no_heartbeat)
    state = TaskiqState()

    async def scenario():
        for event in (app._startup(state), app._shutdown(state)):
            assert event is not None
            await event

    asyncio.run(scenario())

    assert app.broker.consumer_name == app.WORKER_ID
    assert state.worker_id == app.WORKER_ID


def test_worker_without_a_queue_refuses_to_start(monkeypatch):
    monkeypatch.delenv("WORKER_QUEUE")
    config = Settings(_env_file=None)

    with pytest.raises(RuntimeError, match="WORKER_QUEUE"):
        app.make_broker(config, worker_id="w4")


def test_worker_queue_must_be_fast_or_slow():
    with pytest.raises(ValueError, match="worker_queue"):
        Settings.model_validate({"worker_queue": "medium"})


def test_startup_loads_the_library(monkeypatch, redis):
    async def no_heartbeat(*_args, **_kwargs):
        return None

    monkeypatch.setattr(heartbeat, "run", no_heartbeat)
    monkeypatch.setattr(app, "redis_client", lambda _config: redis)
    state = TaskiqState()

    async def scenario():
        for event in (app._startup(state), app._shutdown(state)):
            assert event is not None
            await event
        return await redis.function_list()

    [library] = asyncio.run(scenario())
    assert dict(zip(library[::2], library[1::2], strict=True))["library_name"] == LIBRARY.name
