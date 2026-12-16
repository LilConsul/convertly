"""Fixtures for the batch tests: several distinct uploads and a batch made of them."""

import asyncio
from typing import override

import pytest

from convertly_api.common import dependencies as deps
from convertly_api.common.urls import API_V1
from convertly_api.main import app
from convertly_core.infra import keys


def _broker_defaults():
    """Return (middlewares, formatter, id_generator, result_backend) built from AsyncBroker."""
    from taskiq.abc.broker import AsyncBroker

    class _M(AsyncBroker):
        @override
        async def kick(self, message) -> None:
            pass

        @override
        def listen(self):
            return
            yield

    b = _M()
    return b.middlewares, b.formatter, b.id_generator, b.result_backend


class _FakeUnpackBroker:
    """Records jobs kicked in a test by XADDing them to fakeredis queue:fast.

    Has id_generator / formatter / middlewares from AsyncBroker so AsyncKicker works.
    """

    def __init__(self, redis_server) -> None:
        self._redis_server = redis_server
        self.middlewares, self.formatter, self.id_generator, self.result_backend = (
            _broker_defaults()
        )

    async def startup(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def kick(self, message) -> None:  # type: ignore[override]
        """Append the message to queue:fast in fakeredis, the same way RedisStreamBroker does."""
        import fakeredis

        redis = fakeredis.FakeAsyncRedis(server=self._redis_server, decode_responses=True)
        try:
            msg_bytes = message.message
            data = (
                msg_bytes.decode("utf-8", "replace")
                if isinstance(msg_bytes, bytes)
                else str(msg_bytes)
            )
            await redis.xadd(keys.queue_stream("fast"), {"data": data})
        finally:
            await redis.aclose()

    def listen(self):  # type: ignore[override]
        return
        yield


@pytest.fixture(autouse=True)
def _override_unpack_broker(client, redis_server):  # noqa: ARG001
    """Override the unpack broker dependency with a recording fake (runs after client sets up)."""
    broker = _FakeUnpackBroker(redis_server)
    app.dependency_overrides[deps.get_unpack_broker] = lambda: broker
    yield
    app.dependency_overrides.pop(deps.get_unpack_broker, None)


@pytest.fixture
def uploaded_many(client, make_png):
    """``upload(n)``: upload `n` PNGs with distinct content; returns their ids in order."""

    def upload(n: int) -> list[str]:
        ids: list[str] = []
        for i in range(n):
            png = make_png((i % 256, i // 256, 7))
            response = client.post(f"{API_V1}/files", files={"file": (f"cat{i}.png", png)})
            ids.append(response.json()["id"])
        return ids

    return upload


@pytest.fixture
def submit(client):
    """``submit(**body)``: POST /batches; returns the response."""

    def post(headers=None, **body):
        return client.post(f"{API_V1}/batches", json=body, headers=headers or {})

    return post


@pytest.fixture
def batch_of_three(uploaded_many, submit):
    """A batch of three PNG -> JPG items; its BatchOut body."""
    return submit(file_ids=uploaded_many(3), targets=["jpg"]).json()


@pytest.fixture
def finish_batch(redis):
    """``finish(batch, names, statuses=None)``: finish every item as given and the batch with it.

    A succeeded item gets a result file named from `names`, sharing its source's blob.
    """

    def finish(batch, names, statuses=None, final="succeeded"):
        items = batch["items"]["items"]
        statuses = statuses or ["succeeded"] * len(items)
        for i, (item, name, status) in enumerate(zip(items, names, statuses, strict=True)):
            mapping = {"status": status}
            if status == "succeeded":
                source = asyncio.run(redis.hgetall(f"file:{item['source']['file_id']}"))
                result_id = f"res-{batch['id']}-{i}"
                result = {**source, "kind": "result", "name": name}
                asyncio.run(redis.hset(f"file:{result_id}", mapping=result))
                mapping["result_file"] = result_id
            asyncio.run(redis.hset(f"conv:{item['id']}", mapping=mapping))
        asyncio.run(redis.hset(f"batch:{batch['id']}", "status", final))
        return batch

    return finish
