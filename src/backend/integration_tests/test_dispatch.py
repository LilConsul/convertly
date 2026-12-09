"""The scheduler's dispatcher and the worker's task together: a job kicked twice runs once."""

import asyncio
import hashlib
import io

import fakeredis
import pytest
from PIL import Image
from pydantic import JsonValue  # noqa: TC002 - taskiq validates task arguments at runtime
from taskiq import InMemoryBroker

from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord, now_ms
from convertly_core.infra.storage import LocalStorage
from convertly_scheduler import dispatcher
from convertly_worker import tasks


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (0, 128, 255)).save(buffer, "PNG")
    return buffer.getvalue()


async def seed(redis, storage) -> None:
    """A stored source file and one queued conversion of it, as the API leaves them."""
    data = png_bytes()
    sha = hashlib.sha256(data).hexdigest()
    staged = storage.temp_path()
    staged.write_bytes(data)
    storage.save_file(staged, sha)
    now = now_ms()
    source = FileRecord(
        id="src1",
        owner="o",
        name="cat.png",
        size=len(data),
        format="png",
        sha256=sha,
        created_at=now,
        expires_at=now + 60_000,
        kind="upload",
    )
    conv = ConversionRecord(
        id="c1",
        owner="o",
        source_file="src1",
        source_format="png",
        target="jpg",
        converter="image",
        status=ConversionStatus.NOT_STARTED,
        queue="fast",
        created_at=now,
        expires_at=now + 120_000,
    )
    await redis.hset(keys.file("src1"), mapping=source.to_hash())
    await redis.hset(keys.blob(sha), mapping={"refs": 1, "size": len(data)})
    await redis.hset(keys.conv("c1"), mapping=conv.to_hash())
    await redis.sadd(keys.file_pins("src1"), "c1")
    await redis.rpush(keys.pending("fast", "o"), "c1")
    await redis.rpush(keys.pending_sessions("fast"), "o")
    await redis.hset(keys.worker("w1"), mapping={"queues": "fast", "concurrency": 1})


def test_kick_without_advance_runs_the_job_once(tmp_path, monkeypatch):
    redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
    storage = LocalStorage(tmp_path / "storage")
    payloads: list[dict[str, JsonValue]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, JsonValue]) -> None:
        payloads.append(payload)

    async def die(*_args: object) -> None:
        raise ConnectionError("scheduler died between kick and advance")

    async def scenario():
        await seed(redis, storage)
        with monkeypatch.context() as patch:
            patch.setattr(dispatcher, "_advance", die)
            with pytest.raises(ConnectionError):
                await dispatcher.dispatch(redis, storage, {"fast": broker}, queue="fast")
        # The next scheduler finds the job still at the head and kicks the same attempt again.
        await dispatcher.dispatch(redis, storage, {"fast": broker}, queue="fast")
        for payload in payloads:
            await tasks.process(
                payload, redis=redis, storage=storage, worker_id="w1", broker=broker
            )
        return (
            await redis.hgetall(keys.conv("c1")),
            await redis.zcard(keys.files_owner("o")),
            await redis.lrange(keys.pending("fast", "o"), 0, -1),
        )

    conv, owned_files, pending = asyncio.run(scenario())
    assert [p["attempt"] for p in payloads] == [1, 1]
    assert conv["status"] == "succeeded"
    assert conv["attempts"] == "1"
    assert owned_files == 1  # one result; the source was never indexed for this owner here
    assert pending == []
