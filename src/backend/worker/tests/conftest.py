"""Fixtures for worker tests: fake Redis (with Lua), storage, and records seeded like the API does."""

import asyncio
import hashlib
import io
import os

import fakeredis
import pytest
from PIL import Image

from convertly_core.engine.jobs import Job
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord, now_ms
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings

# convertly_worker.app builds its broker on import and has no default queue.
os.environ.setdefault("WORKER_QUEUE", "fast")


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, storage_dir=tmp_path / "storage", worker_queue="fast")


@pytest.fixture
def redis():
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


# Free bytes the test storage reports, far over any `min_free_space`.
AMPLE_FREE_SPACE = 10**15


@pytest.fixture
def storage(settings, monkeypatch):
    storage = LocalStorage(settings.storage_dir)
    # Never depend on the runner's free disk; a test lowers it to check `min_free_space`.
    monkeypatch.setattr(storage, "free_space", lambda: AMPLE_FREE_SPACE)
    return storage


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (0, 128, 255)).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def seed(redis, storage):
    """Store a source file and a queued conversion of it, as the API would; return the job.

    The job is the conversion's next attempt unless `attempt` says otherwise.
    """

    def factory(
        content=None,
        *,
        target="jpg",
        options=None,
        status=ConversionStatus.NOT_STARTED,
        attempts=0,
        attempt=None,
        cancel=False,
    ):
        data = png_bytes() if content is None else content
        sha = hashlib.sha256(data).hexdigest()
        staged = storage.temp_path()
        staged.write_bytes(data)
        storage.save_file(staged, sha)
        now = now_ms()
        source = FileRecord(
            id="src1",
            owner="owner1",
            name="holiday photo.png",
            size=len(data),
            format="png",
            sha256=sha,
            created_at=now,
            expires_at=now + 60_000,
            kind="upload",
        )
        conv = ConversionRecord(
            id="conv1",
            owner="owner1",
            source_file="src1",
            source_format="png",
            target=target,
            converter="image",
            options=options or {},
            status=status,
            queue="fast",
            created_at=now,
            expires_at=now + 120_000,
            request_id="req-7",
            attempts=attempts,
            cancel=cancel,
        )

        async def write():
            await redis.hset(keys.file("src1"), mapping=source.to_hash())
            await redis.hset(keys.blob(sha), mapping={"refs": 1, "size": len(data)})
            await redis.hset(keys.conv("conv1"), mapping=conv.to_hash())
            await redis.sadd(keys.file_pins("src1"), "conv1")

        asyncio.run(write())
        return Job(
            conversion_id="conv1",
            source=storage.path(sha),
            target=target,
            options=options or {},
            out_dir=storage.work_dir("conv1"),
            request_id="req-7",
            attempt=attempts + 1 if attempt is None else attempt,
        )

    return factory
