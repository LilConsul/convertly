import asyncio
import contextlib
import json

from redis.exceptions import ResponseError
from taskiq.formatters.json_formatter import JSONFormatter
from taskiq.message import TaskiqMessage

from convertly_core.engine.jobs import CONVERT_TASK, UNPACK_TASK
from convertly_core.infra import keys
from convertly_core.infra.reads import load_batch
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    now_ms,
)
from convertly_core.settings import settings
from convertly_scheduler import dispatcher, recovery
from convertly_scheduler.dispatcher import WORKERS_GROUP
from convertly_scheduler.recovery import reap_dead_consumers, recover_lost_jobs


async def run_conv(
    redis,
    conv_id="c1",
    *,
    worker="dead",
    attempts=1,
    cancel=False,
    live=False,
    started_at=2_000,
    beat=None,
):
    """Store a running conversion pinned to its source, as the worker's START leaves it.

    `beat` (``(beat_at, current_jobs)``) also writes the live worker's last heartbeat.
    """
    conv = ConversionRecord(
        id=conv_id,
        owner="o",
        source_file="src",
        source_format="png",
        target="jpg",
        converter="image",
        options={},
        status=ConversionStatus.IN_PROGRESS,
        queue="fast",
        created_at=1_000,
        expires_at=99_999_999_999_999,
        request_id="req",
        attempts=attempts,
        worker=worker,
        started_at=started_at,
        stage=ProgressStage.CONVERTING,
        percent=40,
        cancel=cancel,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    await redis.zadd(keys.CONVS_RUNNING, {conv_id: started_at})
    await redis.sadd(keys.file_pins("src"), conv_id)
    if live:
        await redis.hset(keys.worker(worker), mapping={"queue": "fast", "concurrency": 1})
    if beat is not None:
        beat_at, current = beat
        await redis.hset(
            keys.worker(worker),
            mapping={"beat_at": beat_at, "current_jobs": json.dumps(current)},
        )


async def load(redis, conv_id="c1"):
    return ConversionRecord.from_hash(conv_id, await redis.hgetall(keys.conv(conv_id)))


def test_lost_job_is_requeued_once(redis):
    async def scenario():
        await run_conv(redis)
        first = await recover_lost_jobs(redis)
        second = await recover_lost_jobs(redis)
        return (
            first,
            second,
            await load(redis),
            await redis.lrange(keys.pending("fast", "o"), 0, -1),
            await redis.lrange(keys.pending_sessions("fast"), 0, -1),
            await redis.zscore(keys.CONVS_RUNNING, "c1"),
        )

    first, second, conv, pending, sessions, running = asyncio.run(scenario())
    assert (first, second) == (1, 0)
    assert conv.status is ConversionStatus.NOT_STARTED
    assert conv.attempts == 1
    assert conv.worker is None
    assert pending == ["c1"]
    assert sessions == ["o"]
    assert running is None


def test_job_of_a_live_worker_is_left_alone(redis):
    async def scenario():
        await run_conv(redis, live=True)
        return await recover_lost_jobs(redis), await load(redis)

    moved, conv = asyncio.run(scenario())
    assert moved == 0
    assert conv.status is ConversionStatus.IN_PROGRESS
    assert conv.worker == "dead"


LONG_AGO = 2_000  # started_at far more than two heartbeats back


def test_a_job_its_live_worker_no_longer_runs_is_requeued(redis):
    async def scenario():
        await run_conv(redis, live=True, started_at=LONG_AGO, beat=(now_ms(), []))
        moved = await recover_lost_jobs(redis)
        return moved, await load(redis), await redis.lrange(keys.pending("fast", "o"), 0, -1)

    moved, conv, pending = asyncio.run(scenario())
    assert moved == 1
    assert conv.status is ConversionStatus.NOT_STARTED
    assert conv.worker is None
    assert pending == ["c1"]


def test_a_job_its_live_worker_lists_is_left_alone(redis):
    async def scenario():
        await run_conv(redis, live=True, started_at=LONG_AGO, beat=(now_ms(), ["c1"]))
        return await recover_lost_jobs(redis), await load(redis)

    moved, conv = asyncio.run(scenario())
    assert moved == 0
    assert conv.status is ConversionStatus.IN_PROGRESS


def test_a_job_started_after_the_last_beat_is_left_alone(redis):
    async def scenario():
        await run_conv(redis, live=True, started_at=LONG_AGO, beat=(LONG_AGO - 1, []))
        return await recover_lost_jobs(redis), await load(redis)

    moved, conv = asyncio.run(scenario())
    assert moved == 0
    assert conv.status is ConversionStatus.IN_PROGRESS


def test_a_job_started_within_two_beats_is_left_alone(redis):
    async def scenario():
        started = now_ms() - settings.worker_heartbeat_seconds * 1000
        await run_conv(redis, live=True, started_at=started, beat=(now_ms(), []))
        return await recover_lost_jobs(redis), await load(redis)

    moved, conv = asyncio.run(scenario())
    assert moved == 0
    assert conv.status is ConversionStatus.IN_PROGRESS


def test_lost_cancelled_job_is_cancelled_not_requeued(redis):
    async def scenario():
        await run_conv(redis, cancel=True)
        moved = await recover_lost_jobs(redis)
        return (
            moved,
            await load(redis),
            await redis.exists(keys.pending("fast", "o")),
            await redis.smembers(keys.file_pins("src")),
        )

    moved, conv, pending, pins = asyncio.run(scenario())
    assert moved == 1
    assert conv.status is ConversionStatus.CANCELLED
    assert pending == 0
    assert pins == set()


def test_a_job_lost_too_often_fails(redis):
    async def scenario():
        await run_conv(redis, attempts=3)
        moved = await recover_lost_jobs(redis)
        return moved, await load(redis), await redis.exists(keys.pending("fast", "o"))

    moved, conv, pending = asyncio.run(scenario())
    assert moved == 1
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors == [
        {
            "code": "conversion_failed",
            "message": "The worker running this conversion stopped 3 times.",
        }
    ]
    assert pending == 0


def test_a_running_entry_without_a_record_is_dropped(redis):
    async def scenario():
        await redis.zadd(keys.CONVS_RUNNING, {"ghost": 1})
        return await recover_lost_jobs(redis), await redis.zscore(keys.CONVS_RUNNING, "ghost")

    moved, score = asyncio.run(scenario())
    assert moved == 0
    assert score is None


def restarted_after_load(monkeypatch):
    """Make another worker re-start the conversion right after recovery loaded it."""
    real_load = recovery.load_conversion

    async def load_then_restart(client, conv_id):
        conv = await real_load(client, conv_id)
        await client.hset(keys.conv(conv_id), mapping={"worker": "live", "attempts": 2})
        return conv

    monkeypatch.setattr(recovery, "load_conversion", load_then_restart)


def test_a_job_restarted_after_the_load_is_not_requeued(redis, monkeypatch):
    async def scenario():
        await run_conv(redis)
        restarted_after_load(monkeypatch)
        moved = await recover_lost_jobs(redis)
        return (
            moved,
            await redis.hget(keys.conv("c1"), "status"),
            await redis.hget(keys.conv("c1"), "worker"),
            await redis.exists(keys.pending("fast", "o")),
        )

    moved, status, worker, pending = asyncio.run(scenario())
    assert (moved, status, worker, pending) == (0, "in_progress", "live", 0)


def test_a_job_restarted_after_the_load_is_not_failed(redis, monkeypatch):
    async def scenario():
        await run_conv(redis, attempts=3)
        restarted_after_load(monkeypatch)
        moved = await recover_lost_jobs(redis)
        return moved, await redis.hget(keys.conv("c1"), "status")

    assert asyncio.run(scenario()) == (0, "in_progress")


async def queued_conv(redis, conv_id="c1", *, attempts=0, pending=False):
    """Store a waiting conversion; `pending` also puts it on its session's pending list."""
    conv = ConversionRecord(
        id=conv_id,
        owner="o",
        source_file="src",
        source_format="png",
        target="jpg",
        converter="image",
        status=ConversionStatus.NOT_STARTED,
        queue="fast",
        created_at=1_000,
        expires_at=99_999_999_999_999,
        attempts=attempts,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    if pending:
        await redis.rpush(keys.pending("fast", "o"), conv_id)
        await redis.rpush(keys.pending_sessions("fast"), "o")


async def deliver(redis, consumer, payload, task_name=CONVERT_TASK):
    """Kick `payload` into queue:fast as taskiq does and let `consumer` read it."""
    stream = keys.QUEUE_FAST
    with contextlib.suppress(ResponseError):  # the group exists already
        await redis.xgroup_create(stream, WORKERS_GROUP, id="0", mkstream=True)
    message = JSONFormatter().dumps(
        TaskiqMessage(task_id="t1", task_name=task_name, labels={}, args=[payload], kwargs={})
    )
    await redis.xadd(stream, {"data": message.message})
    await redis.xreadgroup(WORKERS_GROUP, consumer, {stream: ">"}, count=1)


async def consumers(redis):
    return {
        c["name"]: c["pending"] for c in await redis.xinfo_consumers(keys.QUEUE_FAST, WORKERS_GROUP)
    }


def test_a_dead_consumer_is_acked_and_removed(redis):
    async def scenario():
        await run_conv(redis)
        await deliver(redis, "dead", {"conversion_id": "c1", "attempt": 1})
        removed = await reap_dead_consumers(redis)
        return removed, await consumers(redis), await dispatcher._in_flight(redis, "fast")

    removed, left, in_flight = asyncio.run(scenario())
    assert removed == 1
    assert left == {}
    assert in_flight == 0


def test_a_live_consumer_is_left_alone(redis):
    async def scenario():
        await run_conv(redis, worker="live", live=True)
        await deliver(redis, "live", {"conversion_id": "c1", "attempt": 1})
        return await reap_dead_consumers(redis), await consumers(redis)

    assert asyncio.run(scenario()) == (0, {"live": 1})


def test_a_dead_consumers_unstarted_job_goes_back_to_its_session(redis):
    async def scenario():
        await queued_conv(redis)
        await deliver(redis, "dead", {"conversion_id": "c1", "attempt": 1})
        await reap_dead_consumers(redis)
        return (
            await redis.lrange(keys.pending("fast", "o"), 0, -1),
            await redis.lrange(keys.pending_sessions("fast"), 0, -1),
            await consumers(redis),
        )

    assert asyncio.run(scenario()) == (["c1"], ["o"], {})


def test_an_unstarted_job_still_waiting_is_not_queued_twice(redis):
    async def scenario():
        await queued_conv(redis, pending=True)
        await deliver(redis, "dead", {"conversion_id": "c1", "attempt": 1})
        await reap_dead_consumers(redis)
        return (
            await redis.lrange(keys.pending("fast", "o"), 0, -1),
            await redis.lrange(keys.pending_sessions("fast"), 0, -1),
        )

    assert asyncio.run(scenario()) == (["c1"], ["o"])


def test_a_message_of_an_attempt_that_already_started_is_only_acked(redis):
    async def scenario():
        await queued_conv(redis, attempts=1)  # attempt 1 ran and was requeued
        await deliver(redis, "dead", {"conversion_id": "c1", "attempt": 1})
        await reap_dead_consumers(redis)
        return await redis.exists(keys.pending("fast", "o")), await consumers(redis)

    assert asyncio.run(scenario()) == (0, {})


async def unpacking_batch(redis, batch_id="b1"):
    batch = BatchRecord(
        id=batch_id,
        owner="o",
        status=BatchStatus.UNPACKING,
        created_at=1_000,
        source_archive="zip1",
        targets=["jpg"],
    )
    await redis.hset(keys.batch(batch_id), mapping=batch.to_hash())


def test_a_dead_consumers_unpack_message_goes_back_on_the_stream(redis):
    async def scenario():
        await unpacking_batch(redis)
        await deliver(redis, "dead", {"batch_id": "b1"}, task_name=UNPACK_TASK)
        [(old_id, _)] = await redis.xrange(keys.QUEUE_FAST)
        removed = await reap_dead_consumers(redis)
        entries = await redis.xrange(keys.QUEUE_FAST)
        return old_id, removed, entries, await consumers(redis)

    old_id, removed, entries, left = asyncio.run(scenario())
    assert removed == 1
    assert left == {}
    new = [fields for message_id, fields in entries if message_id != old_id]
    assert len(new) == 1
    message = TaskiqMessage.model_validate_json(new[0]["data"])
    assert message.task_name == UNPACK_TASK
    assert message.args == [{"batch_id": "b1"}]


def test_an_unpack_that_lost_its_worker_too_often_fails_the_batch(redis):
    async def scenario():
        await unpacking_batch(redis)
        for attempt in range(settings.job_max_attempts):
            await deliver(redis, f"dead{attempt}", {"batch_id": "b1"}, task_name=UNPACK_TASK)
            await reap_dead_consumers(redis)
        return await load_batch(redis, "b1"), await redis.xlen(keys.QUEUE_FAST)

    batch, length = asyncio.run(scenario())
    assert batch is not None
    assert batch.status is BatchStatus.FAILED
    assert batch.error is not None
    assert batch.error["code"] == recovery.STOPPED
    # Each lost delivery but the last was queued again; the last was only acked.
    assert length == 2 * settings.job_max_attempts - 1
    assert batch.unpack_attempts == settings.job_max_attempts


def test_an_unpack_message_of_a_batch_past_unpacking_is_only_acked(redis):
    async def scenario():
        await deliver(redis, "dead", {"batch_id": "gone"}, task_name=UNPACK_TASK)
        removed = await reap_dead_consumers(redis)
        return removed, await redis.xlen(keys.QUEUE_FAST), await consumers(redis)

    assert asyncio.run(scenario()) == (1, 1, {})


def test_a_malformed_unpack_message_is_acked(redis):
    async def scenario():
        await deliver(redis, "dead", "not an object", task_name=UNPACK_TASK)
        removed = await reap_dead_consumers(redis)
        return removed, await redis.xlen(keys.QUEUE_FAST), await consumers(redis)

    assert asyncio.run(scenario()) == (1, 1, {})


def test_a_dead_consumers_malformed_message_is_acked(redis):
    async def scenario():
        await deliver(redis, "dead", {"nonsense": True})
        return await reap_dead_consumers(redis), await consumers(redis)

    assert asyncio.run(scenario()) == (1, {})


def test_reaping_without_streams_does_nothing(redis):
    assert asyncio.run(reap_dead_consumers(redis)) == 0


def test_a_running_entry_started_after_the_load_is_kept(redis, monkeypatch):
    real_load = recovery.load_conversion

    async def load_then_start(client, conv_id):
        conv = await real_load(client, conv_id)  # still not_started: a stale entry
        await client.hset(keys.conv(conv_id), mapping={"status": "in_progress", "worker": "w"})
        await client.hset(keys.worker("w"), mapping={"queue": "fast", "concurrency": 1})
        return conv

    async def scenario():
        await queued_conv(redis)
        await redis.zadd(keys.CONVS_RUNNING, {"c1": 1})
        monkeypatch.setattr(recovery, "load_conversion", load_then_start)
        await recover_lost_jobs(redis)
        return await redis.zscore(keys.CONVS_RUNNING, "c1")

    assert asyncio.run(scenario()) is not None
