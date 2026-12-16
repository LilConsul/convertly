"""Fixtures for API tests: fake Redis (with Lua) and a temporary storage dir."""

import asyncio
import io
import json
from typing import TYPE_CHECKING, override

import fakeredis
import pytest
from PIL import Image

from convertly_api import main
from convertly_api.common import dependencies as deps
from convertly_api.main import app
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings
from integration_tests.conftest import _fresh_settings, browser_client, use_settings  # noqa: F401 - shared fixtures

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,  # tests of the limits turn them on
        min_free_space=0,  # never depend on the runner's free disk
    )


@pytest.fixture
def redis_server():
    return fakeredis.FakeServer()


@pytest.fixture
def storage(settings):
    return LocalStorage(settings.storage_dir)


def make_redis(server):
    return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)


def _make_broker_defaults():
    """Return (middlewares, formatter, id_generator, result_backend) from AsyncBroker defaults."""
    from taskiq.abc.broker import AsyncBroker

    # Build a minimal concrete subclass once to access defaults.
    class _Minimal(AsyncBroker):
        @override
        async def kick(self, message) -> None:
            pass

        @override
        def listen(self):
            return
            yield

    _broker = _Minimal()
    return _broker.middlewares, _broker.formatter, _broker.id_generator, _broker.result_backend


class _FakeUnpackBroker:
    """A no-op broker for tests: holds AsyncBroker defaults so AsyncKicker works."""

    def __init__(self) -> None:
        self.middlewares, self.formatter, self.id_generator, self.result_backend = (
            _make_broker_defaults()
        )

    async def startup(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def kick(self, message) -> None:  # type: ignore[override]
        pass

    def listen(self):  # type: ignore[override]
        return
        yield


@pytest.fixture
def client(settings, use_settings, redis_server, storage, monkeypatch) -> Iterator[TestClient]:
    use_settings(settings)
    monkeypatch.setattr(main, "reader_client", lambda _config: make_redis(redis_server))
    monkeypatch.setattr(main, "redis_client", lambda _config: make_redis(redis_server))
    _broker = _FakeUnpackBroker()
    monkeypatch.setattr(main, "make_unpack_broker", lambda _config: _broker)
    app.dependency_overrides[deps.get_redis] = lambda: make_redis(redis_server)
    app.dependency_overrides[deps.get_storage] = lambda: storage
    # `get_unpack_broker` is NOT overridden here: batches/conftest.py's autouse fixture installs
    # a recording fake for batch tests; for all others, the dependency is never called (the
    # `create` route only reaches kick_unpack when archive_file_id is set, which no non-batch
    # test does). Without the global override the batches override wins as intended.
    # Non-batch tests that DO hit the route need an override — add it there if needed.
    app.dependency_overrides[deps.get_unpack_broker] = lambda: _broker
    try:
        with browser_client() as test_client:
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
def add_worker(redis):
    """Register a live worker: ``add(worker_id, queue, converter_names)``."""

    def add(worker_id: str, queue: str, names: list[str]) -> None:
        mapping = {"queue": queue, "converters": json.dumps(names)}
        asyncio.run(redis.hset(f"worker:{worker_id}", mapping=mapping))

    return add


@pytest.fixture
def make_png():
    def factory(color=(255, 0, 0)) -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), color).save(buffer, "PNG")
        return buffer.getvalue()

    return factory
