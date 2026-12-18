import asyncio
import logging
from typing import override

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from taskiq import InMemoryBroker
from taskiq.exceptions import SendTaskError

from convertly_core.engine.jobs import CONVERT_TASK, Job
from convertly_core.infra import keys
from convertly_core.infra.logs import install_request_id
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord
from convertly_core.infra.storage import LocalStorage
from convertly_scheduler import dispatcher
from convertly_scheduler.dispatcher import dispatch, free_slots, write_positions

SHA = "b" * 64


class Recorder:
    """A broker that keeps the payloads kicked under `CONVERT_TASK`."""

    def __init__(self):
        self.payloads: list[dict[str, object]] = []
        self.broker = InMemoryBroker(await_inplace=True)

        @self.broker.task(task_name=CONVERT_TASK)
        async def record(payload: dict[str, object]) -> None:
            self.payloads.append(payload)

    def ids(self) -> list[str]:
        return [str(p["conversion_id"]) for p in self.payloads]


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "storage")


@pytest.fixture
def recorder():
    return Recorder()


async def add_worker(redis, worker_id, *, queue="fast", concurrency=1):
    await redis.hset(keys.worker(worker_id), mapping={"queue": queue, "concurrency": concurrency})
    await redis.expire(keys.worker(worker_id), 30)


async def queue_conv(redis, conv_id, owner, **changes):
    """Store a conversion of one shared source file and queue it as the API's submit does."""
    source = FileRecord(
        id="src",
        owner=owner,
        name="cat.png",
        size=10,
        format="png",
        sha256=SHA,
        created_at=1_000,
        expires_at=99_999_999_999_999,
        kind="upload",
    )
    fields = {
        "id": conv_id,
        "owner": owner,
        "source_file": "src",
        "source_format": "png",
        "target": "jpg",
        "converter": "image",
        "options": {"quality": 70},
        "status": ConversionStatus.NOT_STARTED,
        "queue": "fast",
        "created_at": 1_000,
        "expires_at": 99_999_999_999_999,
        "request_id": f"req-{conv_id}",
    }
    conv = ConversionRecord.model_validate(fields | changes)
    await redis.hset(keys.file("src"), mapping=source.to_hash())
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    await redis.rpush(keys.pending("fast", owner), conv_id)
    if await redis.lpos(keys.pending_sessions("fast"), owner) is None:
        await redis.rpush(keys.pending_sessions("fast"), owner)


def run_dispatch(redis, storage, recorder):
    return dispatch(redis, storage, {"fast": recorder.broker}, queue="fast")


def test_no_free_slots_dispatches_nothing(redis, storage, recorder):
    async def scenario():
        await queue_conv(redis, "a1", "a")
        kicked = await run_dispatch(redis, storage, recorder)
        return kicked, await redis.lrange(keys.pending("fast", "a"), 0, -1)

    kicked, pending = asyncio.run(scenario())
    assert kicked == 0
    assert recorder.payloads == []
    assert pending == ["a1"]


def test_free_slots_counts_live_workers_of_that_queue_only(redis):
    async def scenario():
        await add_worker(redis, "w1", concurrency=3)
        await add_worker(redis, "w2", queue="slow", concurrency=4)
        idle = await free_slots(redis, "fast")
        stream = keys.queue_stream("fast")
        await redis.xadd(stream, {"m": "1"})
        await redis.xadd(stream, {"m": "2"})
        await redis.xgroup_create(stream, "workers", id="0")
        waiting = await free_slots(redis, "fast")  # both unread: lag 2
        await redis.xreadgroup("workers", "c1", {stream: ">"}, count=1)
        reading = await free_slots(redis, "fast")  # one pending, one lag
        await redis.xadd(stream, {"m": "3"})
        await redis.xadd(stream, {"m": "4"})
        full = await free_slots(redis, "fast")  # 1 pending + 3 lag > 3 slots: floored
        return idle, waiting, reading, full, await free_slots(redis, "slow")

    assert asyncio.run(scenario()) == (3, 1, 1, 0, 4)


def test_free_slots_counts_a_stream_without_its_group_as_empty(redis):
    async def scenario():
        await add_worker(redis, "w1", concurrency=2)
        await redis.xadd(keys.queue_stream("fast"), {"m": "1"})
        return await free_slots(redis, "fast")

    assert asyncio.run(scenario()) == 2


def test_dispatch_interleaves_sessions(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1", concurrency=2)
        for n in range(1, 6):
            await queue_conv(redis, f"a{n}", "a")
        await queue_conv(redis, "b1", "b")
        kicked = await run_dispatch(redis, storage, recorder)
        return (
            kicked,
            await redis.lrange(keys.pending("fast", "a"), 0, -1),
            await redis.lrange(keys.pending_sessions("fast"), 0, -1),
        )

    kicked, pending_a, sessions = asyncio.run(scenario())
    assert kicked == 2
    assert recorder.ids() == ["a1", "b1"]
    assert pending_a == ["a2", "a3", "a4", "a5"]
    assert sessions == ["a"]  # b has nothing left


def test_kicked_job_is_the_next_attempt(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a", attempts=1)  # a retried conversion
        await run_dispatch(redis, storage, recorder)

    asyncio.run(scenario())
    [payload] = recorder.payloads
    job = Job.model_validate(payload)
    assert job.attempt == 2
    assert job.source == storage.path(SHA)
    assert job.out_dir == storage.work_dir("a1")
    assert job.out_dir.is_dir()
    assert (job.target, job.options, job.request_id) == ("jpg", {"quality": 70}, "req-a1")
    assert job.source_format == "png"  # the API's detection; a blob has no extension


def test_a_cancelled_queued_job_is_skipped(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a", status=ConversionStatus.CANCELLED)
        await queue_conv(redis, "a2", "a")
        await redis.rpush(keys.pending("fast", "a"), "gone")  # its record no longer exists
        await queue_conv(redis, "a3", "a")
        kicked = await run_dispatch(redis, storage, recorder)
        return kicked, await redis.lrange(keys.pending("fast", "a"), 0, -1)

    kicked, pending = asyncio.run(scenario())
    assert kicked == 1
    assert recorder.ids() == ["a2"]
    assert pending == ["gone", "a3"]


def test_skipped_jobs_do_not_use_up_the_slots(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a", status=ConversionStatus.CANCELLED)
        await redis.rpush(keys.pending("fast", "a"), "gone")
        await queue_conv(redis, "a2", "a")
        return await run_dispatch(redis, storage, recorder)

    assert asyncio.run(scenario()) == 1
    assert recorder.ids() == ["a2"]


def test_positions_follow_the_rotation(redis):
    async def scenario():
        for n in range(1, 4):
            await queue_conv(redis, f"a{n}", "a")
        await queue_conv(redis, "b1", "b")
        await redis.rpush(keys.pending("fast", "b"), "ghost")  # its record no longer exists
        await write_positions(redis, queue="fast")
        positions = {
            conv_id: await redis.hget(keys.conv(conv_id), "queue_position")
            for conv_id in ("a1", "a2", "a3", "b1")
        }
        return positions, await redis.exists(keys.conv("ghost"))

    positions, ghost = asyncio.run(scenario())
    # Rotation a, b: a1 b1 a2 ghost a3.
    assert positions == {"a1": "1", "b1": "2", "a2": "3", "a3": "5"}
    assert ghost == 0


def test_write_positions_emits_only_on_change(redis):
    async def positions_of(conv_id):
        entries = await redis.xrange(keys.conv_events(conv_id))
        return [e.get("queue_position") for _, e in entries]

    async def scenario():
        for n in range(1, 4):
            await queue_conv(redis, f"a{n}", "a")
        await write_positions(redis, queue="fast")
        await write_positions(redis, queue="fast")
        first = {c: await positions_of(c) for c in ("a1", "a2", "a3")}
        await redis.lpop(keys.pending("fast", "a"))
        await redis.delete(keys.conv("a1"))
        await write_positions(redis, queue="fast")
        second = {c: await positions_of(c) for c in ("a2", "a3")}
        session = await redis.xrange(keys.session_events("a"))
        return first, second, len(session)

    first, second, session_count = asyncio.run(scenario())
    assert first == {"a1": ["1"], "a2": ["2"], "a3": ["3"]}
    assert second == {"a2": ["2", "1"], "a3": ["3", "2"]}
    assert session_count == 5


def test_positions_stop_at_the_limit_and_skip_started_jobs(redis):
    async def scenario():
        for n in range(1, 4):
            await queue_conv(redis, f"a{n}", "a")
        await queue_conv(redis, "b1", "b", status=ConversionStatus.IN_PROGRESS)
        await write_positions(redis, queue="fast", limit=3)
        return {
            c: await redis.hget(keys.conv(c), "queue_position") for c in ("a1", "a2", "a3", "b1")
        }

    positions = asyncio.run(scenario())
    assert positions == {"a1": "1", "a2": "3", "a3": None, "b1": None}


def test_free_slots_counts_the_whole_stream_when_the_lag_is_unknown(redis):
    async def scenario():
        await add_worker(redis, "w1", concurrency=5)
        stream = keys.queue_stream("fast")
        ids = [await redis.xadd(stream, {"m": str(n)}) for n in range(3)]
        await redis.xgroup_create(stream, "workers", id="0")
        await redis.xreadgroup("workers", "c1", {stream: ">"}, count=1)
        await redis.xdel(stream, ids[1])  # Redis loses track of the lag
        return await free_slots(redis, "fast")

    # 5 slots - 1 pending - XLEN 2 (the lag is nil)
    assert asyncio.run(scenario()) == 2


def test_a_job_whose_source_is_gone_fails(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a", queue_position=1)
        await queue_conv(redis, "a2", "a")
        await redis.sadd(keys.file_pins("src"), "a1", "a2")
        await redis.delete(keys.file("src"))
        kicked = await run_dispatch(redis, storage, recorder)
        fields = await redis.hgetall(keys.conv("a1"))
        conv = ConversionRecord.from_hash("a1", fields)
        return (
            kicked,
            conv,
            await redis.pttl(keys.conv("a1")),
            await redis.smembers(keys.file_pins("src")),
            await redis.lrange(keys.pending("fast", "a"), 0, -1),
        )

    kicked, conv, ttl, pins, pending = asyncio.run(scenario())
    assert kicked == 0  # a2 has no source either
    assert recorder.payloads == []
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors == [
        {"code": "conversion_failed", "message": "The source file of this conversion is gone."}
    ]
    assert conv.queue_position is None
    assert ttl > 0
    assert pins == set()
    assert pending == []


def test_dispatch_skips_at_most_max_skips_per_call(redis, storage, recorder, monkeypatch):
    monkeypatch.setattr(dispatcher, "MAX_SKIPS", 2)

    async def scenario():
        await add_worker(redis, "w1")
        await redis.rpush(keys.pending("fast", "a"), "gone1", "gone2", "gone3")
        await redis.rpush(keys.pending_sessions("fast"), "a")
        await run_dispatch(redis, storage, recorder)
        return await redis.lrange(keys.pending("fast", "a"), 0, -1)

    assert asyncio.run(scenario()) == ["gone3"]


def test_a_job_that_cannot_be_built_fails_and_the_rest_are_dispatched(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1", concurrency=2)
        await queue_conv(redis, "a1", "a", source_file="bad")
        await redis.hset(keys.file("bad"), mapping={"sha256": "not-a-sha256"})
        await queue_conv(redis, "b1", "b")
        kicked = await run_dispatch(redis, storage, recorder)
        conv = ConversionRecord.from_hash("a1", await redis.hgetall(keys.conv("a1")))
        return kicked, conv, await redis.lrange(keys.pending("fast", "a"), 0, -1)

    kicked, conv, pending = asyncio.run(scenario())
    assert kicked == 1
    assert recorder.ids() == ["b1"]
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "conversion_failed"
    assert pending == []


class FailingBroker(InMemoryBroker):
    """A broker whose sends fail as when Redis drops the connection during XADD."""

    @override
    async def kick(self, message):
        raise RedisConnectionError("connection reset")


def test_a_failed_kick_leaves_the_conversion_waiting(redis, storage):
    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a")
        with pytest.raises(SendTaskError):
            await dispatch(redis, storage, {"fast": FailingBroker()}, queue="fast")
        return (
            await redis.hget(keys.conv("a1"), "status"),
            await redis.lrange(keys.pending("fast", "a"), 0, -1),
        )

    assert asyncio.run(scenario()) == ("not_started", ["a1"])


def test_write_positions_reloads_a_lost_library(redis):
    async def scenario():
        await queue_conv(redis, "a1", "a")
        await redis.function_flush()  # Redis lost its functions (an empty volume, FUNCTION FLUSH)
        await write_positions(redis, queue="fast")
        return await redis.hget(keys.conv("a1"), "queue_position")

    assert asyncio.run(scenario()) == "1"


def test_positions_carry_an_estimated_start(redis, monkeypatch):
    monkeypatch.setattr("convertly_scheduler.dispatcher.now_ms", lambda: 50_000)

    async def scenario():
        await add_worker(redis, "w1", concurrency=2)
        await redis.hset(keys.metrics("queue"), "fast|run_ms", "1000")
        for n in range(1, 5):
            await queue_conv(redis, f"a{n}", "a")
        await write_positions(redis, queue="fast")
        return [await redis.hget(keys.conv(f"a{n}"), "estimated_start") for n in range(1, 5)]

    # Two slots, nothing in flight: positions 1 and 2 start now, 3 after one run's half, ...
    assert asyncio.run(scenario()) == ["50000", "50000", "50500", "51000"]


def test_positions_have_no_estimate_without_a_worker(redis):
    async def scenario():
        await redis.hset(keys.metrics("queue"), "fast|run_ms", "1000")
        await queue_conv(redis, "a1", "a")
        await write_positions(redis, queue="fast")
        return await redis.hget(keys.conv("a1"), "estimated_start")

    assert asyncio.run(scenario()) is None


def test_dispatch_counts_the_jobs_it_kicked(redis, storage, recorder):
    async def scenario():
        await add_worker(redis, "w1", concurrency=2)
        for n in range(1, 4):
            await queue_conv(redis, f"a{n}", "a")
        await run_dispatch(redis, storage, recorder)
        return await redis.hgetall(keys.metrics("dispatched"))

    assert asyncio.run(scenario()) == {"fast": "2"}


def test_a_dispatch_logs_as_the_request_that_submitted_it(redis, storage, recorder, caplog):
    caplog.set_level(logging.INFO)
    install_request_id()  # the entry point does it in production

    async def scenario():
        await add_worker(redis, "w1")
        await queue_conv(redis, "a1", "a")
        await run_dispatch(redis, storage, recorder)

    asyncio.run(scenario())

    [line] = [r for r in caplog.records if r.getMessage().startswith("Dispatched a1")]
    assert line.__dict__["request_id"] == "req-a1"
    assert line.__dict__["conversion_id"] == "a1"
