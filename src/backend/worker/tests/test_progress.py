import asyncio
import logging

import pytest
from redis.exceptions import RedisError

from convertly_core.framework.progress import Progress
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus, ProgressStage
from convertly_worker.progress import ProgressReporter, Throttle, to_public

CONVERTING = ProgressStage.CONVERTING


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        (Progress(0.0, "start"), (CONVERTING, None, 0)),
        (Progress(1.0, "done"), (CONVERTING, None, 100)),
        (Progress(0.5, "encode"), (CONVERTING, "encode", 50)),
    ],
)
def test_to_public_maps_core_stages(report, expected):
    assert to_public(report) == expected


def test_throttle_drops_fast_small_updates():
    throttle = Throttle()
    sent = [
        throttle.admit(CONVERTING, None, percent, now)
        for now, percent in [(0.0, 0), (0.1, 5), (0.3, 5), (0.6, 5)]
    ]
    assert sent == [True, False, True, False]


def test_throttle_passes_step_changes():
    throttle = Throttle()
    assert throttle.admit(CONVERTING, "decode", 10, 0.0)
    assert throttle.admit(CONVERTING, "encode", 10, 0.01)


def test_reporter_writes_through_progress_script(seed, redis):
    seed(status=ConversionStatus.IN_PROGRESS)
    run = asyncio.run
    run(redis.hset(keys.conv("conv1"), mapping={"status": "in_progress", "worker": "w1"}))
    conv = ConversionRecord.from_hash("conv1", run(redis.hgetall(keys.conv("conv1"))))

    async def scenario():
        reporter = ProgressReporter(redis, conv, "w1", asyncio.get_running_loop())
        await asyncio.to_thread(reporter, Progress(0.0, "start"))
        await asyncio.to_thread(reporter, Progress(0.4, "encode"))
        await reporter.flush()
        return await redis.hgetall(keys.conv("conv1")), await redis.xrange(
            keys.conv_events("conv1")
        )

    fields, entries = run(scenario())
    assert fields["stage"] == "converting"
    assert fields["step"] == "encode"
    assert fields["percent"] == "40"
    # The core's "start" (converting, 0 %) repeats what START already wrote, so only "encode" is sent.
    assert [entry["step"] for _, entry in entries] == ["encode"]


def test_reporter_swallows_redis_errors(seed, redis, monkeypatch):
    seed()
    conv = ConversionRecord.from_hash("conv1", asyncio.run(redis.hgetall(keys.conv("conv1"))))

    async def boom(*_args: object, **_kwargs: object):
        raise RedisError("down")

    monkeypatch.setattr(redis, "fcall", boom)

    async def scenario():
        reporter = ProgressReporter(redis, conv, "w1", asyncio.get_running_loop())
        await asyncio.to_thread(reporter, Progress(0.5, "encode"))
        await reporter.packaging()
        await reporter.flush()

    asyncio.run(scenario())


def test_reporter_swallows_unexpected_write_errors(seed, redis, monkeypatch, caplog):
    seed()
    conv = ConversionRecord.from_hash("conv1", asyncio.run(redis.hgetall(keys.conv("conv1"))))

    async def boom(*_args: object, **_kwargs: object):
        raise RuntimeError("bug")

    monkeypatch.setattr(redis, "fcall", boom)

    async def scenario():
        reporter = ProgressReporter(redis, conv, "w1", asyncio.get_running_loop())
        await asyncio.to_thread(reporter, Progress(0.5, "encode"))
        await asyncio.to_thread(reporter, Progress(0.9, "mux"))
        await reporter.flush()

    with caplog.at_level(logging.WARNING, logger="convertly_worker.progress"):
        asyncio.run(scenario())
    assert "Could not write progress" in caplog.text
