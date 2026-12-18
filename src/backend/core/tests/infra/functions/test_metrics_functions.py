"""The Redis functions count what they change in the ``metrics:*`` hashes."""

import asyncio

import fakeredis
import pytest

from convertly_core.infra import keys
from convertly_core.infra.functions.conversions import (
    CANCEL,
    FINISH,
    REQUEUE,
    SET_POSITION,
    START,
    SUCCEED,
)
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    StoredError,
    now_ms,
)

NOW = now_ms()  # finished conversions expire from it: never in the past


def conversion(**changes: object) -> ConversionRecord:
    fields: dict[str, object] = {
        "id": "c1",
        "owner": "o",
        "source_file": "f1",
        "source_format": "png",
        "target": "jpg",
        "converter": "pillow",
        "status": ConversionStatus.NOT_STARTED,
        "queue": "fast",
        "created_at": NOW,
        "expires_at": NOW + 10**9,
    }
    return ConversionRecord.model_validate(fields | changes)


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


def run(coro):
    return asyncio.run(coro)


async def seed(redis, conv):
    await redis.hset(keys.conv(conv.id), mapping=conv.to_hash())


async def hash_of(redis, name):
    return await redis.hgetall(keys.metrics(name))


def result_file() -> FileRecord:
    return FileRecord(
        id="r1",
        owner="o",
        name="a.jpg",
        size=10,
        format="jpg",
        sha256="ab" * 32,
        created_at=NOW,
        expires_at=NOW + 10**9,
        kind="result",
    )


def test_start_observes_the_first_wait_and_finish_the_run(redis):
    async def scenario():
        conv = conversion()
        await seed(redis, conv)
        await START(redis, conv, attempt=1, worker="w", now=NOW + 700)
        conv = conv.model_copy(update={"attempts": 1})
        await SUCCEED(redis, conv, result_file(), worker="w", now=NOW + 2_700, report=None)
        # A redelivered copy without the lease counts nothing.
        await SUCCEED(redis, conv, result_file(), worker="w", now=NOW + 2_900, report=None)
        return (
            await hash_of(redis, "wait"),
            await hash_of(redis, "run"),
            await hash_of(redis, "conversions"),
            await hash_of(redis, "queue"),
        )

    wait, ran, conversions, queue = run(scenario())

    assert wait == {"pillow|fast|1000": "1", "pillow|fast|sum": "700"}
    assert ran == {"pillow|fast|succeeded|2500": "1", "pillow|fast|succeeded|sum": "2000"}
    assert conversions == {"pillow|fast|succeeded": "1"}
    assert queue == {"fast|wait_ms": "700", "fast|run_ms": "2000"}


def test_a_failure_counts_each_error_code(redis):
    async def scenario():
        conv = conversion()
        await seed(redis, conv)
        await START(redis, conv, attempt=1, worker="w", now=NOW)
        error = StoredError(code="timeout", message="Too slow.")
        await FINISH(
            redis,
            conv,
            ConversionStatus.FAILED,
            worker="w",
            errors=[error],
            now=NOW + 4_000_000,
        )
        return await hash_of(redis, "failures"), await hash_of(redis, "run")

    failures, ran = run(scenario())

    assert failures == {"pillow|timeout": "1"}
    assert ran["pillow|fast|failed|inf"] == "1"


def test_a_queued_cancel_counts_but_has_no_run_time(redis):
    async def scenario():
        conv = conversion()
        await seed(redis, conv)
        await CANCEL(redis, conv, now=NOW + 5)
        return await hash_of(redis, "conversions"), await hash_of(redis, "run")

    conversions, ran = run(scenario())

    assert conversions == {"pillow|fast|cancelled": "1"}
    assert ran == {}


def test_a_retry_counts_once_and_its_wait_is_not_observed(redis):
    async def scenario():
        conv = conversion(queued_at=NOW + 100)
        await seed(redis, conv)
        await START(redis, conv, attempt=1, worker="w", now=NOW + 600)
        await REQUEUE(redis, conv, worker="w")
        await START(redis, conv, attempt=2, worker="w2", now=NOW + 90_000)
        return await hash_of(redis, "retries"), await hash_of(redis, "wait")

    retries, wait = run(scenario())

    assert retries == {"pillow|fast": "1"}
    assert wait == {"pillow|fast|500": "1", "pillow|fast|sum": "500"}


def test_the_moving_average_weighs_a_new_sample_by_a_fifth(redis):
    async def scenario():
        for n, run_ms in (("a", 1000), ("b", 2000)):
            conv = conversion(id=n)
            await seed(redis, conv)
            await START(redis, conv, attempt=1, worker="w", now=NOW)
            await FINISH(
                redis,
                conv,
                ConversionStatus.CANCELLED,
                worker="w",
                errors=[],
                now=NOW + run_ms,
            )
        return await redis.hget(keys.metrics("queue"), "fast|run_ms")

    assert run(scenario()) == "1200"


def test_set_position_stores_the_estimate_and_emits_it_with_a_new_position(redis):
    async def scenario():
        conv = conversion()
        await seed(redis, conv)
        await SET_POSITION(redis, "c1", "o", position=3, estimated_start=NOW + 9_000)
        await SET_POSITION(redis, "c1", "o", position=3, estimated_start=NOW + 8_000)
        stored = await redis.hget(keys.conv("c1"), "estimated_start")
        events = [fields for _, fields in await redis.xrange(keys.conv_events("c1"))]
        await SET_POSITION(redis, "c1", "o", position=2)
        return stored, events, await redis.hget(keys.conv("c1"), "estimated_start")

    stored, events, cleared = run(scenario())

    assert stored == str(NOW + 8_000)
    assert len(events) == 1
    assert events[0]["estimated_start"] == str(NOW + 9_000)
    assert cleared is None


def test_start_clears_the_estimate(redis):
    async def scenario():
        conv = conversion(estimated_start=NOW + 50)
        await seed(redis, conv)
        await START(redis, conv, attempt=1, worker="w", now=NOW)
        return await redis.hget(keys.conv("c1"), "estimated_start")

    assert run(scenario()) is None
