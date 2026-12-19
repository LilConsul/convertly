import asyncio

import fakeredis
from fastapi import FastAPI

from convertly_api import main
from convertly_core.infra.functions import LIBRARY


def library_names(server: fakeredis.FakeServer) -> set[str]:
    """The libraries loaded in `server` (FUNCTION LIST answers flat [field, value, ...] lists)."""
    listed = fakeredis.FakeRedis(server=server, decode_responses=True).function_list()
    return {dict(zip(lib[::2], lib[1::2], strict=True))["library_name"] for lib in listed}


def start_and_stop(monkeypatch, server: fakeredis.FakeServer) -> None:
    def fake_client(_config):
        return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    monkeypatch.setattr(main, "redis_client", fake_client)
    monkeypatch.setattr(main, "reader_client", fake_client)

    async def scenario() -> None:
        async with main.lifespan(FastAPI()):
            pass

    asyncio.run(scenario())


def test_lifespan_loads_the_library(monkeypatch) -> None:
    server = fakeredis.FakeServer()

    start_and_stop(monkeypatch, server)

    assert library_names(server) == {LIBRARY.name}


def test_lifespan_with_redis_down_still_starts(monkeypatch, caplog) -> None:
    server = fakeredis.FakeServer()
    server.connected = False

    start_and_stop(monkeypatch, server)

    assert "could not reach redis to load the functions library" in caplog.text.lower()
