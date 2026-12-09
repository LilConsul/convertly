import asyncio
import logging
from typing import TYPE_CHECKING, override

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from convertly_api.events.reader import StreamReader
from convertly_api.main import reader_client

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from convertly_api.events.reader import Subscription
    from convertly_api.events.schemas import StreamEntry

KEY = "conv:c1:events"
WAIT = 5  # seconds; a test that waits this long has failed


def make_redis(server: fakeredis.FakeServer | None = None) -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=server or fakeredis.FakeServer(), decode_responses=True)


async def with_reader[T](
    redis: fakeredis.FakeAsyncRedis,
    scenario: Callable[[StreamReader], Awaitable[T]],
    **options: int,
) -> T:
    """Run `scenario` while the reader runs; stop the reader afterwards."""
    reader = StreamReader(redis, block_ms=50, **options)
    async with asyncio.TaskGroup() as tg:
        task = tg.create_task(reader.run())
        try:
            async with asyncio.timeout(WAIT):
                return await scenario(reader)
        finally:
            task.cancel()


async def add(redis: fakeredis.FakeAsyncRedis, key: str, n: int) -> str:
    return str(await redis.xadd(key, {"n": str(n)}))


async def catch_up(redis: fakeredis.FakeAsyncRedis, key: str, after: str) -> list[StreamEntry]:
    entries = await redis.xrange(key, min=f"({after}", max="+")
    return [
        (str(entry_id), {str(k): str(v) for k, v in (fields or {}).items()})
        for entry_id, fields in entries or []
    ]


async def take(subscription: Subscription, count: int) -> list[StreamEntry]:
    entries: list[StreamEntry] = []
    async for entry in subscription:
        entries.append(entry)
        if len(entries) == count:
            break
    return entries


async def drain(subscription: Subscription) -> list[StreamEntry]:
    return [entry async for entry in subscription]


def test_delivers_new_entries():
    redis = make_redis()

    async def scenario(reader: StreamReader) -> tuple[list[StreamEntry], list[str]]:
        sub = reader.subscribe(KEY, after="0-0")
        ids = [await add(redis, KEY, 1), await add(redis, KEY, 2)]
        return await take(sub, 2), ids

    entries, ids = asyncio.run(with_reader(redis, scenario))
    assert entries == [(ids[0], {"n": "1"}), (ids[1], {"n": "2"})]


def test_two_subscribers_share_one_stream():
    redis = make_redis()

    async def scenario(reader: StreamReader):
        first = reader.subscribe(KEY, after="0-0")
        second = reader.subscribe(KEY, after="0-0")
        entry_id = await add(redis, KEY, 1)
        return await take(first, 1), await take(second, 1), reader.followed, entry_id

    first, second, followed, entry_id = asyncio.run(with_reader(redis, scenario))
    assert first == second == [(entry_id, {"n": "1"})]
    assert followed == {KEY}


def test_entry_between_catch_up_and_join_is_delivered_once():
    redis = make_redis()

    async def scenario(reader: StreamReader) -> tuple[list[str], list[str]]:
        first = reader.subscribe(KEY, after="0-0")
        ids = [await add(redis, KEY, 1), await add(redis, KEY, 2)]
        await take(first, 2)  # the reader's cursor is now past both

        # A second client joins below the cursor: register first, then catch up.
        second = reader.subscribe(KEY, after="0-0")
        ids.append(await add(redis, KEY, 3))  # between joining and catching up
        await take(first, 1)  # the reader has queued entry 3 for the second client too
        seen = []
        for entry_id, _ in await catch_up(redis, KEY, after="0-0"):
            seen.append(entry_id)
            second.mark_sent(entry_id)
        ids.append(await add(redis, KEY, 4))
        seen.extend(entry_id for entry_id, _ in await take(second, 1))
        return seen, ids

    seen, ids = asyncio.run(with_reader(redis, scenario))
    assert seen == ids


def test_slow_subscriber_is_dropped():
    redis = make_redis()

    async def scenario(reader: StreamReader):
        slow = reader.subscribe(KEY, after="0-0")
        fast = reader.subscribe(KEY, after="0-0")
        received = []
        for n in range(5):
            await add(redis, KEY, n)
            received.extend(await take(fast, 1))
        return received, await drain(slow), reader.followed

    received, slow_entries, followed = asyncio.run(with_reader(redis, scenario, queue_size=2))
    assert [fields["n"] for _, fields in received] == ["0", "1", "2", "3", "4"]
    assert len(slow_entries) <= 2  # its iteration ended
    assert followed == {KEY}


def test_close_unfollows_key():
    redis = make_redis()

    async def scenario(reader: StreamReader):
        first = reader.subscribe(KEY, after="0-0")
        second = reader.subscribe(KEY, after="0-0")
        first.close()
        still = reader.followed
        second.close()
        second.close()  # idempotent
        return still, reader.followed, await drain(first), await drain(second)

    still, after, first_entries, second_entries = asyncio.run(with_reader(redis, scenario))
    assert still == {KEY}
    assert after == set()
    assert first_entries == second_entries == []


def test_stopping_the_reader_ends_subscriptions():
    redis = make_redis()

    async def scenario() -> list[StreamEntry]:
        reader = StreamReader(redis, block_ms=50)
        sub = reader.subscribe(KEY, after="0-0")
        async with asyncio.timeout(WAIT), asyncio.TaskGroup() as tg:
            task = tg.create_task(reader.run())
            await asyncio.sleep(0.1)
            task.cancel()
        return await drain(sub)

    assert asyncio.run(scenario()) == []


def test_reader_uses_one_connection():
    server = fakeredis.FakeServer()
    writer = make_redis(server)
    reader_redis = make_redis(server)  # the reader's own client: its pool counts only the reader

    async def scenario(reader: StreamReader) -> list[StreamEntry]:
        subs = [reader.subscribe(f"conv:c{n}:events", after="0-0") for n in range(200)]
        await asyncio.sleep(0.1)  # a few XREADs over all 200 keys
        await add(writer, "conv:c199:events", 1)
        return await take(subs[-1], 1)

    entries = asyncio.run(with_reader(reader_redis, scenario))
    pool = reader_redis.connection_pool
    assert len(entries) == 1
    assert len(pool._in_use_connections) + len(pool._available_connections) <= 1


class FlakyRedis(fakeredis.FakeAsyncRedis):
    """Its first XREAD fails as if Redis were unreachable."""

    failed = False

    @override
    async def xread(self, *args, **kwargs):
        if not self.failed:
            self.failed = True
            raise RedisConnectionError("Redis went away")
        return await super().xread(*args, **kwargs)


def test_reader_survives_redis_error(caplog):
    server = fakeredis.FakeServer()
    writer = make_redis(server)

    async def scenario(reader: StreamReader) -> list[StreamEntry]:
        sub = reader.subscribe(KEY, after="0-0")
        await add(writer, KEY, 1)
        return await take(sub, 1)

    flaky = FlakyRedis(server=server, decode_responses=True)
    with caplog.at_level(logging.WARNING):
        entries = asyncio.run(with_reader(flaky, scenario))
    assert [fields for _, fields in entries] == [{"n": "1"}]
    assert "Redis went away" in caplog.text


class BuggyRedis(fakeredis.FakeAsyncRedis):
    """Its first XREAD fails with an error that is not a Redis one."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.failed = asyncio.Event()

    @override
    async def xread(self, *args, **kwargs):
        if not self.failed.is_set():
            self.failed.set()
            raise TypeError("unexpected")
        return await super().xread(*args, **kwargs)


def test_reader_survives_an_unexpected_error(caplog):
    server = fakeredis.FakeServer()
    writer = make_redis(server)

    async def scenario(reader: StreamReader) -> list[StreamEntry]:
        first = reader.subscribe("other:events", after="0-0")
        await buggy.failed.wait()  # the first XREAD raised the TypeError
        first.close()
        sub = reader.subscribe(KEY, after="0-0")
        await add(writer, KEY, 1)
        return await take(sub, 1)

    buggy = BuggyRedis(server=server, decode_responses=True)
    with caplog.at_level(logging.WARNING):
        entries = asyncio.run(with_reader(buggy, scenario))
    assert [fields for _, fields in entries] == [{"n": "1"}]
    assert "unexpected error" in caplog.text


def test_app_runs_one_reader_on_its_own_client(client):
    assert isinstance(client.app.state.reader, StreamReader)


def test_reader_client_times_out_after_the_block(settings):
    kwargs = reader_client(settings).connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == settings.redis_timeout_seconds + 2


def test_subscribe_rejects_a_malformed_id():
    reader = StreamReader(make_redis())
    with pytest.raises(ValueError, match="not a stream entry id"):
        reader.subscribe(KEY, after="nope")
    assert reader.followed == set()


def test_joining_below_a_long_history_is_not_dropped():
    redis = make_redis()

    async def scenario() -> tuple[list[str], list[str]]:
        ids = [str(await redis.xadd(KEY, {"n": str(n)})) for n in range(600)]
        reader = StreamReader(redis, block_ms=50)  # the default queue size
        sub = reader.subscribe(KEY, after="0-0")  # nothing marked sent: the reader replays it all
        async with asyncio.timeout(WAIT), asyncio.TaskGroup() as tg:
            task = tg.create_task(reader.run())
            try:
                return [entry_id for entry_id, _ in await take(sub, 600)], ids
            finally:
                task.cancel()

    seen, ids = asyncio.run(scenario())
    assert seen == ids
