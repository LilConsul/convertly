"""Upload -> convert -> worker -> status -> download, in process: the API's TestClient on fake
Redis, with the worker's task called directly on the job the API queued.
"""

import asyncio
import io

import fakeredis
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from taskiq import InMemoryBroker

from convertly_api.common import dependencies as deps
from convertly_api.main import app
from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings
from convertly_worker import heartbeat, tasks


@pytest.fixture
def stack(tmp_path, use_settings):
    settings = Settings(_env_file=None, storage_dir=tmp_path / "storage", cookie_secure=False)
    server = fakeredis.FakeServer()
    storage = LocalStorage(settings.storage_dir)
    queued: list[dict[str, object]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, object]) -> None:
        queued.append(payload)

    def redis():
        return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    use_settings(settings)
    app.dependency_overrides[deps.get_redis] = redis
    app.dependency_overrides[deps.get_storage] = lambda: storage
    app.dependency_overrides[deps.get_broker] = lambda: broker
    try:
        with TestClient(app) as client:
            yield client, queued, redis, storage, settings
    finally:
        app.dependency_overrides.clear()


def test_upload_convert_poll_download(stack):
    client, queued, redis, storage, settings = stack
    asyncio.run(heartbeat.beat(redis(), "w1", settings=settings, started_at=0))
    assert client.get("/api/v1/ready").status_code == 200
    client.get("/api/v1/session")
    png = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 30)).save(png, "PNG")

    upload = client.post("/api/v1/files", files={"file": ("cat.png", png.getvalue())})
    assert upload.status_code == 201
    created = client.post(
        "/api/v1/conversions",
        json={"file_id": upload.json()["id"], "targets": ["jpg"], "options": {"quality": 70}},
    )
    assert created.status_code == 202
    location = created.headers["location"]
    assert client.get(location).json()["status"] == "not_started"

    [payload] = queued
    asyncio.run(tasks.process(payload, redis=redis(), storage=storage, worker_id="w1"))

    status = client.get(location).json()
    assert status["status"] == "succeeded"
    assert status["errors"] == []
    download = client.get(f"{status['result']['href']}/content")
    assert download.status_code == 200
    assert download.content[:2] == b"\xff\xd8"
    assert 'filename="cat.jpg"' in download.headers["content-disposition"]
    assert Image.open(io.BytesIO(download.content)).size == (8, 8)
    assert asyncio.run(redis().smembers(f"file:{upload.json()['id']}:pins")) == set()
