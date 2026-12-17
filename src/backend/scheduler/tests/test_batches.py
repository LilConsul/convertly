"""The batches job: release held items, publish summaries, finish batches."""

import asyncio
import functools
import json
import logging
from typing import TYPE_CHECKING, override

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from taskiq import InMemoryBroker

from convertly_core.engine.jobs import UNPACK_TASK
from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    ProgressStage,
    now_ms,
)
from convertly_core.infra.scripts import CANCEL, TAKE_UPLOAD, cancel_args, take_upload_args
from convertly_scheduler.batches import RECOUNT_EVERY_MS, tick_batches

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from taskiq.message import BrokerMessage

NOW = now_ms()
# The fast queue's broker for ticks that queue no unpack.
IDLE = InMemoryBroker()


class _UnpackBroker(InMemoryBroker):
    """Runs kicked tasks in place; its sends fail, as when Redis drops the XADD, while `fail`."""

    fail = False

    @override
    async def kick(self, message: BrokerMessage) -> None:
        if self.fail:
            raise RedisConnectionError("connection reset")
        await super().kick(message)


class Unpacks:
    """A fast-queue broker that keeps the payloads kicked under `UNPACK_TASK`."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, object]] = []
        self.broker = _UnpackBroker(await_inplace=True)

        @self.broker.task(task_name=UNPACK_TASK)
        async def record(payload: dict[str, object]) -> None:
            self.payloads.append(payload)


@pytest.fixture
def unpacks() -> Unpacks:
    return Unpacks()


def sync(
    scenario: Callable[..., Coroutine[object, object, None]],
) -> Callable[..., None]:
    """Run an async test body with `asyncio.run`, keeping its fixtures."""

    @functools.wraps(scenario)
    def test(*args: object, **kwargs: object) -> None:
        asyncio.run(scenario(*args, **kwargs))

    return test


def conv(conv_id: str, **changes: object) -> ConversionRecord:
    fields: dict[str, object] = {
        "id": conv_id,
        "owner": "o",
        "source_file": f"src-{conv_id}",
        "source_format": "png",
        "target": "jpg",
        "converter": "image",
        "status": ConversionStatus.NOT_STARTED,
        "stage": ProgressStage.HELD,
        "queue": "fast",
        "created_at": NOW,
        "expires_at": NOW + 86_400_000,
        "batch": "b1",
    }
    return ConversionRecord.model_validate(fields | changes)


async def store(redis, record: ConversionRecord) -> None:
    await redis.hset(keys.conv(record.id), mapping=record.to_hash())


async def make_batch(redis, *items: ConversionRecord, held: list[str] | None = None) -> None:
    batch = BatchRecord(id="b1", owner="o", status=BatchStatus.IN_PROGRESS, created_at=NOW)
    await redis.hset(keys.batch("b1"), mapping=batch.to_hash())
    for item in items:
        await store(redis, item)
        await redis.rpush(keys.batch_items("b1"), item.id)
    for item_id in held if held is not None else [item.id for item in items]:
        await redis.rpush(keys.batch_held("b1"), item_id)
    await redis.sadd(keys.BATCHES_OPEN, "b1")
    await redis.zadd(keys.batches_owner("o"), {"b1": NOW})


async def finish(redis, conv_id: str, status: str = "succeeded") -> None:
    await redis.hset(keys.conv(conv_id), mapping={"status": status, "percent": "100"})
    await redis.srem(keys.convs_active("o"), conv_id)


async def stages(redis, *ids: str) -> list[str]:
    return [str(await redis.hget(keys.conv(conv_id), "stage")) for conv_id in ids]


async def entries(redis, stream: str) -> list[dict[str, str]]:
    return [dict(fields) for _, fields in await redis.xrange(stream)]


@pytest.fixture(autouse=True)
def _limit_two(use_settings, settings):
    use_settings(settings.model_copy(update={"max_active_conversions": 2}))


@sync
async def test_held_items_are_released_as_singles_finish(redis):
    for single in ("s1", "s2"):
        await store(redis, conv(single, stage=ProgressStage.QUEUED, batch=None))
        await redis.sadd(keys.convs_active("o"), single)
    await make_batch(redis, conv("a"), conv("b"), conv("c"))

    await tick_batches(redis, IDLE, now=NOW)
    assert await stages(redis, "a", "b", "c") == ["held", "held", "held"]

    await finish(redis, "s1")
    await tick_batches(redis, IDLE, now=NOW)
    assert await stages(redis, "a", "b", "c") == ["queued", "held", "held"]
    assert await redis.lrange(keys.pending("fast", "o"), 0, -1) == ["a"]


@sync
async def test_cancelled_held_item_is_skipped_and_counted(redis):
    await make_batch(redis, conv("a"), conv("b"), conv("c"))
    await redis.sadd(keys.convs_active("o"), "x1", "x2")
    await store(redis, conv("x1", stage=ProgressStage.QUEUED, batch=None))
    await store(redis, conv("x2", stage=ProgressStage.QUEUED, batch=None))
    script_keys, argv = cancel_args(conv("a"), now=NOW)
    assert await redis.eval(CANCEL, len(script_keys), *script_keys, *argv) == "cancelled"

    await finish(redis, "x1")
    await tick_batches(redis, IDLE, now=NOW)

    assert await stages(redis, "b", "c") == ["queued", "held"]
    summary = json.loads(await redis.hget(keys.batch("b1"), "summary"))
    assert (summary["cancelled"], summary["queued"], summary["held"]) == (1, 1, 1)


@sync
async def test_summary_is_published_only_when_it_changes(redis):
    await make_batch(redis, conv("a"))
    await tick_batches(redis, IDLE, now=NOW)
    await tick_batches(redis, IDLE, now=NOW)
    batch_events = await entries(redis, keys.batch_events("b1"))
    assert [entry["event"] for entry in batch_events] == ["batch"]
    assert json.loads(batch_events[0]["summary"])["queued"] == 1
    session = [
        entry
        for entry in await entries(redis, keys.session_events("o"))
        if entry["event"] == "batch"
    ]
    assert len(session) == 1
    assert session[0]["batch_id"] == "b1"


@sync
async def test_batch_finishes_once_with_done_and_batch_done(redis):
    await make_batch(redis, conv("a"), conv("b"), held=[])
    await finish(redis, "a")
    await finish(redis, "b", "failed")
    await tick_batches(redis, IDLE, now=NOW)
    await tick_batches(redis, IDLE, now=NOW)

    batch = await redis.hgetall(keys.batch("b1"))
    assert batch["status"] == "partially_succeeded"
    assert batch["finished_at"] == str(NOW)
    assert not await redis.sismember(keys.BATCHES_OPEN, "b1")
    done = [
        entry for entry in await entries(redis, keys.batch_events("b1")) if entry["event"] == "done"
    ]
    assert done == [{"event": "done", "batch_id": "b1", "status": "partially_succeeded"}]
    session = await entries(redis, keys.session_events("o"))
    assert [entry for entry in session if entry["event"] == "batch_done"] == [
        {"event": "batch_done", "batch_id": "b1", "status": "partially_succeeded"}
    ]


@sync
async def test_finished_batch_expires_with_its_latest_item(redis):
    late = NOW + 99_000_000
    await make_batch(redis, conv("a"), conv("b", expires_at=late), held=[])
    await finish(redis, "a")
    await finish(redis, "b")
    await tick_batches(redis, IDLE, now=NOW)
    assert await redis.hget(keys.batch("b1"), "expires_at") == str(late)
    for key in (keys.batch("b1"), keys.batch_items("b1"), keys.batch_events("b1")):
        assert await redis.pexpiretime(key) == late


@sync
async def test_one_broken_batch_does_not_stop_the_others(redis, caplog):
    await redis.hset(keys.batch("bad"), mapping={"owner": "o", "status": "nonsense"})
    await redis.sadd(keys.BATCHES_OPEN, "bad")
    await make_batch(redis, conv("a"))
    with caplog.at_level(logging.ERROR):
        await tick_batches(redis, IDLE, now=NOW)
    assert await stages(redis, "a") == ["queued"]
    assert "bad" in caplog.text


@sync
async def test_a_gone_batch_leaves_the_open_set(redis):
    await redis.sadd(keys.BATCHES_OPEN, "gone")
    await tick_batches(redis, IDLE, now=NOW)
    assert not await redis.sismember(keys.BATCHES_OPEN, "gone")


@sync
async def test_a_tick_keeps_the_owners_batch_index_while_a_batch_is_open(redis):
    await make_batch(redis, conv("a"))
    await redis.pexpire(keys.batches_owner("o"), 60_000)  # another batch of the owner finished
    await tick_batches(redis, IDLE, now=NOW)
    assert await redis.pttl(keys.batches_owner("o")) == -1


@sync
async def test_the_final_counts_are_published_before_done(redis):
    await make_batch(redis, conv("a"), conv("b"), held=[])
    await finish(redis, "a")
    await finish(redis, "b", "failed")
    await tick_batches(redis, IDLE, now=NOW)
    events = await entries(redis, keys.batch_events("b1"))
    assert [entry["event"] for entry in events] == ["batch", "done"]
    final = json.loads(events[0]["summary"])
    assert (final["succeeded"], final["failed"], final["percent"]) == (1, 1, 100)


@sync
async def test_the_older_batch_gets_a_freed_slot_first(redis):
    older = BatchRecord(id="zz", owner="o", status=BatchStatus.IN_PROGRESS, created_at=NOW - 1000)
    newer = BatchRecord(id="aa", owner="o", status=BatchStatus.IN_PROGRESS, created_at=NOW)
    for batch, item in ((older, "old"), (newer, "new")):
        await redis.hset(keys.batch(batch.id), mapping=batch.to_hash())
        await store(redis, conv(item, batch=batch.id))
        await redis.rpush(keys.batch_items(batch.id), item)
        await redis.rpush(keys.batch_held(batch.id), item)
        await redis.sadd(keys.BATCHES_OPEN, batch.id)
    await store(redis, conv("busy", stage=ProgressStage.QUEUED, batch=None))
    await redis.sadd(keys.convs_active("o"), "busy")  # one of the two slots taken
    await tick_batches(redis, IDLE, now=NOW)
    assert await stages(redis, "old", "new") == ["queued", "held"]


async def make_zip_batch(
    redis, status: BatchStatus, *, created_at: int, kicked_at: int | None = None
) -> None:
    batch = BatchRecord(
        id="b1",
        owner="o",
        status=status,
        created_at=created_at,
        kicked_at=kicked_at,
        source_archive="zip1",
        targets=["jpg"],
        request_id="req-1",
    )
    await redis.hset(keys.batch("b1"), mapping=batch.to_hash())
    await redis.sadd(keys.BATCHES_OPEN, "b1")
    await redis.zadd(keys.batches_owner("o"), {"b1": created_at})
    await redis.sadd(keys.file_pins("zip1"), "b1", "other")


@sync
async def test_unpacking_batch_times_out(redis, settings):
    timeout_ms = int(settings.queue_timeout_seconds * 1000)
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW - timeout_ms)

    await tick_batches(redis, IDLE, now=NOW)

    batch = BatchRecord.from_hash(
        "b1", {str(k): str(v) for k, v in (await redis.hgetall(keys.batch("b1"))).items()}
    )
    assert batch.status is BatchStatus.FAILED
    assert batch.error is not None
    assert batch.error["code"] == "timeout"
    assert batch.finished_at == NOW
    assert not await redis.sismember(keys.BATCHES_OPEN, "b1")
    assert await redis.smembers(keys.file_pins("zip1")) == {"other"}
    done = [e for e in await entries(redis, keys.batch_events("b1")) if e["event"] == "done"]
    assert done == [{"event": "done", "batch_id": "b1", "status": "failed"}]


@sync
async def test_a_timed_out_batch_releases_the_files_taken_from_its_zip(redis, settings):
    timeout_ms = int(settings.queue_timeout_seconds * 1000)
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW - timeout_ms)
    entry = FileRecord(
        id=entry_file_id("b1", 0),
        owner="o",
        name="a.png",
        size=10,
        format="png",
        sha256="ab" * 32,
        created_at=NOW,
        expires_at=NOW + 10 * timeout_ms,
        kind="upload",
        batch="b1",
    )
    script_keys, argv = take_upload_args(entry, index=0, quota=1_000)
    await redis.eval(TAKE_UPLOAD, len(script_keys), *script_keys, *argv)  # a worker that died

    await tick_batches(redis, IDLE, now=NOW)

    assert await redis.hget(keys.batch("b1"), "status") == "failed"
    assert not await redis.exists(keys.file(entry.id))
    assert int(await redis.hget(keys.quota("o"), "bytes") or 0) == 0


@sync
async def test_the_unpack_timeout_counts_from_the_kick(redis, settings, unpacks):
    timeout_ms = int(settings.queue_timeout_seconds * 1000)
    await make_zip_batch(
        redis, BatchStatus.UNPACKING, created_at=NOW - 2 * timeout_ms, kicked_at=NOW - 1
    )

    await tick_batches(redis, unpacks.broker, now=NOW)

    assert await redis.hget(keys.batch("b1"), "status") == "unpacking"


@sync
async def test_young_unpacking_batch_is_not_failed(redis, settings, unpacks):
    timeout_ms = int(settings.queue_timeout_seconds * 1000)
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW - timeout_ms + 1)

    await tick_batches(redis, unpacks.broker, now=NOW)

    assert await redis.hget(keys.batch("b1"), "status") == "unpacking"
    assert await redis.sismember(keys.BATCHES_OPEN, "b1")
    assert await redis.smembers(keys.file_pins("zip1")) == {"b1", "other"}
    assert await entries(redis, keys.batch_events("b1")) == []


@sync
async def test_an_unpacking_batch_is_queued_once(redis, unpacks):
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW)

    for tick in range(3):
        await tick_batches(redis, unpacks.broker, now=NOW + tick)

    assert unpacks.payloads == [{"schema_version": 1, "batch_id": "b1", "request_id": "req-1"}]
    assert await redis.hget(keys.batch("b1"), "kicked_at") == str(NOW)
    assert await redis.hget(keys.batch("b1"), "status") == "unpacking"


@sync
async def test_a_failed_send_is_retried_on_the_next_tick(redis, unpacks, caplog):
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW)
    unpacks.broker.fail = True

    with caplog.at_level(logging.ERROR):
        await tick_batches(redis, unpacks.broker, now=NOW)

    assert unpacks.payloads == []
    assert await redis.hget(keys.batch("b1"), "kicked_at") is None
    assert "Queueing the unpack of batch b1 failed" in caplog.text

    unpacks.broker.fail = False
    await tick_batches(redis, unpacks.broker, now=NOW + 1)

    assert [p["batch_id"] for p in unpacks.payloads] == ["b1"]
    assert await redis.hget(keys.batch("b1"), "kicked_at") == str(NOW + 1)


@pytest.mark.parametrize("status", [BatchStatus.IN_PROGRESS, BatchStatus.CANCELLED])
@sync
async def test_a_batch_past_unpacking_is_not_queued(redis, unpacks, status):
    await make_zip_batch(redis, status, created_at=NOW)

    await tick_batches(redis, unpacks.broker, now=NOW)

    assert unpacks.payloads == []
    assert await redis.hget(keys.batch("b1"), "kicked_at") is None


@sync
async def test_a_timed_out_batch_is_not_queued(redis, settings, unpacks):
    timeout_ms = int(settings.queue_timeout_seconds * 1000)
    await make_zip_batch(redis, BatchStatus.UNPACKING, created_at=NOW - timeout_ms)

    await tick_batches(redis, unpacks.broker, now=NOW)

    assert unpacks.payloads == []
    assert await redis.hget(keys.batch("b1"), "status") == "failed"


@sync
async def test_finish_releases_the_zip_pin(redis):
    await make_zip_batch(redis, BatchStatus.IN_PROGRESS, created_at=NOW)
    await store(redis, conv("a"))
    await redis.rpush(keys.batch_items("b1"), "a")
    await finish(redis, "a")

    await tick_batches(redis, IDLE, now=NOW)

    assert await redis.hget(keys.batch("b1"), "status") == "succeeded"
    assert await redis.smembers(keys.file_pins("zip1")) == {"other"}


@sync
async def test_items_are_recounted_after_a_new_session_event(redis):
    await make_batch(redis, conv("a"), held=[])
    await tick_batches(redis, IDLE, now=NOW)  # counts and publishes; its own event is no change
    await redis.hset(keys.conv("a"), "status", "in_progress")  # a change that emitted nothing
    await tick_batches(redis, IDLE, now=NOW)
    summary = json.loads(await redis.hget(keys.batch("b1"), "summary"))
    assert (summary["held"], summary["running"]) == (1, 0)
    # Every item change appends to the session's stream; that makes the next tick count.
    await redis.xadd(keys.session_events("o"), {"event": "progress", "conversion_id": "a"})
    await tick_batches(redis, IDLE, now=NOW)
    summary = json.loads(await redis.hget(keys.batch("b1"), "summary"))
    assert (summary["held"], summary["running"]) == (0, 1)


@sync
async def test_a_change_without_an_event_is_counted_within_a_minute(redis):
    await make_batch(redis, conv("a"), held=[])
    await tick_batches(redis, IDLE, now=NOW)
    await redis.delete(keys.conv("a"))  # its hash expired: no event says so
    await tick_batches(redis, IDLE, now=NOW + RECOUNT_EVERY_MS - 1)
    assert json.loads(await redis.hget(keys.batch("b1"), "summary"))["failed"] == 0
    await tick_batches(redis, IDLE, now=NOW + RECOUNT_EVERY_MS)
    assert await redis.hget(keys.batch("b1"), "status") == "failed"


@sync
async def test_the_schedulers_own_event_is_not_recounted(redis):
    await make_batch(redis, conv("a"), held=[])
    await tick_batches(redis, IDLE, now=NOW)
    [(own_id, _)] = await redis.xrevrange(keys.session_events("o"), count=1)
    assert await redis.hget(keys.batch("b1"), "counted_at_event") == own_id


@sync
async def test_a_finished_batch_leaves_the_owners_open_batches(redis):
    await make_batch(redis, conv("a"), held=[])
    await redis.sadd(keys.batches_open_owner("o"), "b1")
    await finish(redis, "a")
    await tick_batches(redis, IDLE, now=NOW)
    assert await redis.hget(keys.batch("b1"), "status") == "succeeded"
    assert not await redis.sismember(keys.batches_open_owner("o"), "b1")
