import asyncio
import json

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus, now_ms
from convertly_core.settings import settings
from convertly_scheduler import recovery
from convertly_scheduler.recovery import recover_lost_jobs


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
        stage="convert",
        percent=40,
        cancel=cancel,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    await redis.zadd(keys.CONVS_RUNNING, {conv_id: started_at})
    await redis.sadd(keys.file_pins("src"), conv_id)
    if live:
        await redis.hset(keys.worker(worker), mapping={"queues": "fast", "concurrency": 1})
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
    real_load = recovery._load

    async def load_then_restart(client, conv_id):
        conv = await real_load(client, conv_id)
        await client.hset(keys.conv(conv_id), mapping={"worker": "live", "attempts": 2})
        return conv

    monkeypatch.setattr(recovery, "_load", load_then_restart)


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
