import asyncio

import fakeredis
import pytest

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.loader import load
from convertly_scheduler.libraries import GRACE_MS, OldLibraries

NOW = 1_000_000_000


def old_release(digest: str) -> str:
    """A library text of another release of ours: same base, another hash."""
    name = f"{LIBRARY.base}_{digest}"
    return (
        f"#!lua name={name}\n"
        f"redis.register_function{{function_name = 'noop_{digest}', "
        "callback = function(KEYS, ARGV) return 1 end}\n"
    )


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
    asyncio.run(load(client, LIBRARY))
    return client


def names(redis: fakeredis.FakeAsyncRedis) -> set[str]:
    listed = asyncio.run(redis.function_list())
    return {dict(zip(lib[::2], lib[1::2], strict=True))["library_name"] for lib in listed}


def test_an_old_release_goes_once_its_grace_passed(redis) -> None:
    asyncio.run(redis.function_load(old_release("00000000")))
    old = f"{LIBRARY.base}_00000000"
    libraries = OldLibraries()

    assert asyncio.run(libraries.sweep(redis, now=NOW)) == []
    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS - 1)) == []
    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS)) == [old]
    assert names(redis) == {LIBRARY.name}
    assert libraries.first_seen == {}


def test_the_own_library_always_stays(redis) -> None:
    libraries = OldLibraries()
    asyncio.run(libraries.sweep(redis, now=NOW))

    assert asyncio.run(libraries.sweep(redis, now=NOW + 10 * GRACE_MS)) == []
    assert names(redis) == {LIBRARY.name}


def test_a_library_a_live_worker_reports_stays(redis) -> None:
    asyncio.run(redis.function_load(old_release("11111111")))
    asyncio.run(redis.hset(keys.worker("w1"), mapping={"functions": f"{LIBRARY.base}_11111111"}))
    libraries = OldLibraries()
    asyncio.run(libraries.sweep(redis, now=NOW))

    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS)) == []
    assert f"{LIBRARY.base}_11111111" in names(redis)


def test_a_library_of_another_name_is_never_touched(redis) -> None:
    other = (
        "#!lua name=someone_else\n"
        "redis.register_function{function_name = 'theirs', "
        "callback = function(KEYS, ARGV) return 1 end}\n"
    )
    asyncio.run(redis.function_load(other))
    libraries = OldLibraries()
    asyncio.run(libraries.sweep(redis, now=NOW))

    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS)) == []
    assert "someone_else" in names(redis)


def test_a_library_loaded_again_waits_a_new_grace(redis) -> None:
    text = old_release("22222222")
    asyncio.run(redis.function_load(text))
    libraries = OldLibraries()
    asyncio.run(libraries.sweep(redis, now=NOW))
    asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS))  # deleted
    asyncio.run(redis.function_load(text))  # an old service called it and loaded it again

    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS + 1)) == []
    assert asyncio.run(libraries.sweep(redis, now=NOW + 2 * GRACE_MS + 1)) == [
        f"{LIBRARY.base}_22222222"
    ]


def test_a_library_deleted_by_someone_else_meanwhile(redis, monkeypatch) -> None:
    asyncio.run(redis.function_load(old_release("33333333")))
    libraries = OldLibraries()
    asyncio.run(libraries.sweep(redis, now=NOW))
    real_delete = redis.function_delete

    async def gone_first(name: str) -> object:
        await real_delete(name)
        return await real_delete(name)  # "Library not found"

    monkeypatch.setattr(redis, "function_delete", gone_first)

    assert asyncio.run(libraries.sweep(redis, now=NOW + GRACE_MS)) == []
