import asyncio

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus, ProgressStage
from convertly_core.settings import settings
from convertly_scheduler import queue_timeout
from convertly_scheduler.queue_timeout import fail_waiting_too_long

NOW = 1_800_000_000_000  # epoch ms
TIMEOUT_MS = int(settings.queue_timeout_seconds * 1000)
HOUR_MS = 3_600_000
OLD = NOW - TIMEOUT_MS - HOUR_MS  # waited an hour past the timeout
FRESH = NOW - HOUR_MS


async def queue_conv(
    redis, conv_id, *, owner="o", queue="fast", created_at=OLD, status=ConversionStatus.NOT_STARTED
):
    """Store a conversion, pin its source and queue it as the API's submit does."""
    conv = ConversionRecord(
        id=conv_id,
        owner=owner,
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        status=status,
        queue=queue,
        created_at=created_at,
        expires_at=NOW + 10_000_000,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    await redis.sadd(keys.file_pins("f1"), conv_id)
    if status is ConversionStatus.NOT_STARTED:
        await redis.rpush(keys.pending(queue, owner), conv_id)
        if await redis.lpos(keys.pending_sessions(queue), owner) is None:
            await redis.rpush(keys.pending_sessions(queue), owner)


async def status_of(redis, conv_id):
    return await redis.hget(keys.conv(conv_id), "status")


def test_waiting_too_long_fails_and_unpins(redis):
    async def scenario():
        await queue_conv(redis, "c1")  # created over 24 h ago, and no worker serves the queue

        assert await fail_waiting_too_long(redis, now=NOW) == 1

        conv = ConversionRecord.from_hash("c1", await redis.hgetall(keys.conv("c1")))
        assert conv.status is ConversionStatus.FAILED
        assert conv.errors == [
            {"code": "timeout", "message": "The conversion waited too long in the queue."}
        ]
        assert await redis.smembers(keys.file_pins("f1")) == set()
        assert await redis.lrange(keys.pending("fast", "o"), 0, -1) == []

    asyncio.run(scenario())


def test_waiting_too_long_frees_the_active_slot(redis):
    async def scenario():
        await queue_conv(redis, "c1")
        await queue_conv(redis, "c2", created_at=FRESH)
        await redis.sadd(keys.convs_active("o"), "c1", "c2")

        assert await fail_waiting_too_long(redis, now=NOW) == 1

        assert await redis.smembers(keys.convs_active("o")) == {"c2"}

    asyncio.run(scenario())


def test_recent_waiting_kept(redis):
    async def scenario():
        await queue_conv(redis, "c1", created_at=FRESH)

        assert await fail_waiting_too_long(redis, now=NOW) == 0

        assert await status_of(redis, "c1") == "not_started"
        assert await redis.lrange(keys.pending("fast", "o"), 0, -1) == ["c1"]
        assert await redis.smembers(keys.file_pins("f1")) == {"c1"}

    asyncio.run(scenario())


def test_running_not_touched(redis):
    async def scenario():
        await queue_conv(redis, "c1", status=ConversionStatus.IN_PROGRESS)
        # A stale entry on a pending list (e.g. a requeue in flight) must not fail a started one.
        await redis.rpush(keys.pending("fast", "o"), "c1")
        await redis.rpush(keys.pending_sessions("fast"), "o")

        assert await fail_waiting_too_long(redis, now=NOW) == 0

        assert await status_of(redis, "c1") == "in_progress"
        assert await redis.smembers(keys.file_pins("f1")) == {"c1"}

    asyncio.run(scenario())


def test_both_queues_walked(redis):
    async def scenario():
        await queue_conv(redis, "fast1", queue="fast")
        await queue_conv(redis, "slow1", queue="slow", owner="p")

        assert await fail_waiting_too_long(redis, now=NOW) == 2

        assert await status_of(redis, "fast1") == "failed"
        assert await status_of(redis, "slow1") == "failed"

    asyncio.run(scenario())


def test_every_overdue_conversion_of_one_owner_fails(redis):
    async def scenario():
        # Failing one takes it off the list, so an index walk that ignores it skips the next.
        for i in range(1100):  # more than two chunks of 500
            await queue_conv(redis, f"c{i}", created_at=OLD if i % 3 else FRESH)
        overdue = {f"c{i}" for i in range(1100) if i % 3}

        assert await fail_waiting_too_long(redis, now=NOW) == len(overdue)

        left = set(await redis.lrange(keys.pending("fast", "o"), 0, -1))
        assert left == {f"c{i}" for i in range(0, 1100, 3)}

    asyncio.run(scenario())


def test_a_missing_record_is_skipped(redis):
    async def scenario():
        await redis.rpush(keys.pending("fast", "o"), "ghost")
        await redis.rpush(keys.pending_sessions("fast"), "o")
        await queue_conv(redis, "c1")

        assert await fail_waiting_too_long(redis, now=NOW) == 1

    asyncio.run(scenario())


def test_a_conversion_started_after_collection_is_not_failed(redis, monkeypatch):
    async def scenario():
        await queue_conv(redis, "c1")
        await redis.sadd(keys.convs_active("o"), "c1")
        real = queue_timeout.fail_waiting

        async def start_then_fail(redis, conv, error):
            # A worker starts it between the walk and the failing.
            await redis.hset(keys.conv("c1"), "status", "in_progress")
            await redis.zadd(keys.CONVS_RUNNING, {"c1": 1})
            return await real(redis, conv, error)

        monkeypatch.setattr(queue_timeout, "fail_waiting", start_then_fail)

        assert await fail_waiting_too_long(redis, now=NOW) == 0

        assert await status_of(redis, "c1") == "in_progress"
        assert await redis.smembers(keys.file_pins("f1")) == {"c1"}
        assert await redis.zscore(keys.CONVS_RUNNING, "c1") == 1
        assert await redis.smembers(keys.convs_active("o")) == {"c1"}  # it keeps its slot

    asyncio.run(scenario())


async def hold_in_batch(redis, conv_id, *, created_at, released_at=None, owner="o"):
    """A batch `b-{conv_id}` of `owner` created at `created_at` holding one item, `conv_id`."""
    batch = f"b-{conv_id}"
    conv = ConversionRecord(
        id=conv_id,
        owner=owner,
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        status=ConversionStatus.NOT_STARTED,
        stage=ProgressStage.HELD,
        queue="fast",
        created_at=created_at,
        expires_at=NOW + 10_000_000,
        batch=batch,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())
    fields = {"owner": owner, "status": "in_progress", "created_at": str(created_at)}
    if released_at is not None:
        fields["released_at"] = str(released_at)
    await redis.hset(keys.batch(batch), mapping=fields)
    await redis.rpush(keys.batch_held(batch), conv_id)
    await redis.sadd(keys.BATCHES_OPEN, batch)


def test_held_items_of_an_owner_that_released_nothing_for_long_time_out(redis):
    async def scenario():
        await hold_in_batch(redis, "old", created_at=OLD, owner="idle")
        await hold_in_batch(redis, "stale", created_at=OLD, released_at=OLD, owner="stuck")
        await hold_in_batch(redis, "new", created_at=FRESH, owner="fresh")

        assert await queue_timeout.fail_held_too_long(redis, now=NOW) == 2
        assert await status_of(redis, "old") == "failed"
        assert await status_of(redis, "stale") == "failed"
        assert await status_of(redis, "new") == "not_started"

    asyncio.run(scenario())


def test_an_old_batch_that_keeps_releasing_does_not_time_out(redis):
    async def scenario():
        await hold_in_batch(redis, "busy", created_at=OLD, released_at=FRESH)
        assert await queue_timeout.fail_held_too_long(redis, now=NOW) == 0
        assert await status_of(redis, "busy") == "not_started"

    asyncio.run(scenario())


def test_a_later_batch_waits_while_the_owners_earlier_one_releases(redis):
    async def scenario():
        # Free slots go to the owner's oldest batch first, so this one released nothing yet.
        await hold_in_batch(redis, "earlier", created_at=OLD, released_at=FRESH)
        await hold_in_batch(redis, "later", created_at=OLD)
        assert await queue_timeout.fail_held_too_long(redis, now=NOW) == 0
        assert await status_of(redis, "later") == "not_started"

    asyncio.run(scenario())


def test_a_broken_batch_does_not_stop_the_held_timeout(redis):
    async def scenario():
        await redis.hset(keys.batch("a-broken"), mapping={"owner": "o", "created_at": "soon"})
        await redis.sadd(keys.BATCHES_OPEN, "a-broken")
        await hold_in_batch(redis, "old", created_at=OLD)
        assert await queue_timeout.fail_held_too_long(redis, now=NOW) == 1
        assert await status_of(redis, "old") == "failed"

    asyncio.run(scenario())


def test_a_released_item_waits_from_its_release(redis):
    async def scenario():
        await queue_conv(redis, "released", created_at=OLD)
        await redis.hset(keys.conv("released"), "queued_at", str(FRESH))
        assert await fail_waiting_too_long(redis, now=NOW) == 0
        assert await status_of(redis, "released") == "not_started"

    asyncio.run(scenario())
