"""Fixtures for API tests: fake Redis (with Lua), a temporary storage dir and a recording broker."""

import io
from typing import TYPE_CHECKING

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
from integration_tests.conftest import _fresh_settings, use_settings  # noqa: F401 - shared fixtures

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, storage_dir=tmp_path / "storage", cookie_secure=False)


@pytest.fixture
def redis_server():
    return fakeredis.FakeServer()


@pytest.fixture
def storage(settings):
    return LocalStorage(settings.storage_dir)


@pytest.fixture
def queued():
    """Payloads the API put on the queue, in order."""
    return []


@pytest.fixture
def broker(queued):
    memory = InMemoryBroker(await_inplace=True)

    @memory.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, object]) -> None:
        queued.append(payload)

    return memory


def make_redis(server):
    return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)


@pytest.fixture
def client(settings, use_settings, redis_server, storage, broker) -> Iterator[TestClient]:
    use_settings(settings)
    app.dependency_overrides[deps.get_redis] = lambda: make_redis(redis_server)
    app.dependency_overrides[deps.get_storage] = lambda: storage
    app.dependency_overrides[deps.get_broker] = lambda: broker
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def redis_down(redis_server):
    """Make every Redis call fail as if the server were unreachable."""
    redis_server.connected = False


@pytest.fixture
def redis(redis_server):
    """A client on the same fake server the app uses, for arranging and checking state."""
    return make_redis(redis_server)


@pytest.fixture
def make_png():
    def factory(color=(255, 0, 0)) -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), color).save(buffer, "PNG")
        return buffer.getvalue()

    return factory
