import asyncio

from taskiq import InMemoryBroker

from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import settings
from convertly_scheduler.main import dispatch_job, recover_job


def test_dispatch_job_kicks_then_places_the_rest(redis, tmp_path):
    kicked: list[str] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, object]) -> None:
        kicked.append(str(payload["conversion_id"]))

    async def scenario():
        await redis.hset(keys.file("src"), mapping={"sha256": "c" * 64})
        await redis.hset(keys.worker("w1"), mapping={"queues": "fast", "concurrency": 1})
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
