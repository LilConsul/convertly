import asyncio
import json

from taskiq.acks import AcknowledgeType
from taskiq_redis import RedisStreamBroker

from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra.records import now_ms
from convertly_core.settings import Settings
from convertly_worker import app, heartbeat, main


def test_broker_reads_the_fast_stream_with_acks():
    assert isinstance(app.broker, RedisStreamBroker)
    assert app.broker.queue_name == "queue:fast"
    assert app.broker.find_task(CONVERT_TASK) is not None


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
        "queues": "fast",
        "concurrency": "2",
        "current_jobs": "[]",
        "started_at": "123",
    }
    assert before <= beat_at <= now_ms()
    ttl = asyncio.run(redis.ttl("worker:w1"))
    assert 0 < ttl <= 3 * settings.worker_heartbeat_seconds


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

    broker = app.make_broker(config)
    asyncio.run(heartbeat.beat(redis, "w3", settings=config, started_at=1))

    assert broker.queue_name == "queue:slow"
    assert asyncio.run(redis.hget("worker:w3", "queues")) == "slow"


def test_worker_waits_for_running_tasks_on_shutdown(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "run_worker", lambda args: calls.append(args) or 0)

    main.run()

    [args] = calls
    assert args.wait_tasks_timeout == 300


def test_broker_reads_one_message_at_a_time():
    # A batch would hold jobs a busy worker cannot start yet while idle workers wait.
    assert app.make_broker(Settings(_env_file=None)).count == 1
