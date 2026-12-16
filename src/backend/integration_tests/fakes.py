"""Fakes shared by the API and integration tests (`api/tests/conftest.py` imports them)."""

from typing import TYPE_CHECKING, override

import fakeredis
from taskiq.abc.broker import AsyncBroker

from convertly_core.infra import keys

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from taskiq.acks import AckableMessage
    from taskiq.message import BrokerMessage


class FakeUnpackBroker(AsyncBroker):
    """The unpack broker of the API tests.

    When `redis_server` is given, every kicked message is XADDed to ``queue:fast`` in that
    fakeredis server, as the real stream broker would, so tests can read it back and hand it to
    the worker. Without it the broker drops what it is given.
    """

    def __init__(self, redis_server: fakeredis.FakeServer | None = None) -> None:
        super().__init__()
        self._redis_server = redis_server

    @override
    async def kick(self, message: BrokerMessage) -> None:
        if self._redis_server is None:
            return
        redis = fakeredis.FakeAsyncRedis(server=self._redis_server, decode_responses=True)
        try:
            data = message.message.decode("utf-8", "replace")
            await redis.xadd(keys.queue_stream("fast"), {"data": data})
        finally:
            await redis.aclose()

    @override
    async def listen(self) -> AsyncGenerator[bytes | AckableMessage]:
        return
        yield
