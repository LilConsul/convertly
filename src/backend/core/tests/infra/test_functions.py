import asyncio
import logging

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from convertly_core.infra import functions
from convertly_core.infra.functions import (
    Function,
    Library,
    call,
    load,
    load_at_startup,
    parse_library,
)

TEST_LIB = """#!lua name=convertly_test
redis.register_function{function_name = 'echo', callback = function(KEYS, ARGV) return ARGV[1] end}
redis.register_function{function_name = 'boom', callback = function(KEYS, ARGV)
  return redis.error_reply('boom')
end}
"""


def make_redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.fixture
def lib() -> Library:
    return parse_library(TEST_LIB)


@pytest.fixture
def loads(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every `load` call `call` makes, by library names; the libraries are still loaded."""
    seen: list[tuple[str, ...]] = []
    real = functions.load

    async def counting(redis, *libraries: Library) -> None:
        seen.append(tuple(library.name for library in libraries))
        await real(redis, *libraries)

    monkeypatch.setattr(functions, "load", counting)
    return seen


def test_parse_library_takes_the_name_from_the_header(lib: Library) -> None:
    assert lib.name == "convertly_test"
    assert lib.text == TEST_LIB


def test_parse_library_without_header_raises() -> None:
    with pytest.raises(ValueError, match="#!lua name="):
        parse_library("redis.register_function('f', function() return 1 end)")


def test_a_library_knows_the_functions_it_registers(lib: Library) -> None:
    assert lib.registered == {"echo", "boom"}
    assert lib.function("echo") == Function(library=lib, name="echo")


def test_a_function_the_library_does_not_register_is_refused(lib: Library) -> None:
    with pytest.raises(ValueError, match="registers no function 'missing'"):
        lib.function("missing")


def test_call_loads_a_missing_library_and_retries(lib: Library, loads) -> None:
    redis = make_redis()

    assert asyncio.run(call(redis, lib.function("echo"), [], ["hi"])) == "hi"
    assert loads == [("convertly_test",)]


def test_call_recovers_after_function_flush(lib: Library) -> None:
    redis = make_redis()
    asyncio.run(load(redis, lib))
    asyncio.run(redis.function_flush())

    assert asyncio.run(call(redis, lib.function("echo"), [], ["hi"])) == "hi"


def test_call_does_not_reload_a_loaded_library(lib: Library, loads) -> None:
    redis = make_redis()
    asyncio.run(load(redis, lib))
    loads.clear()

    assert asyncio.run(call(redis, lib.function("echo"), ["k"], ["hi"])) == "hi"
    assert loads == []


def test_call_raises_a_function_error_without_reloading(lib: Library, loads) -> None:
    redis = make_redis()
    asyncio.run(load(redis, lib))
    loads.clear()

    with pytest.raises(ResponseError, match="boom"):
        asyncio.run(call(redis, lib.function("boom"), [], []))
    assert loads == []


def test_call_gives_up_after_one_retry(lib: Library, loads) -> None:
    # A library that does not register the function it is asked for (built by hand: `function`
    # refuses it), so the reload cannot help.
    redis = make_redis()

    with pytest.raises(ResponseError, match="Function not found"):
        asyncio.run(call(redis, Function(library=lib, name="missing"), [], []))
    assert loads == [("convertly_test",)]


def test_load_at_startup_loads_the_libraries(lib: Library) -> None:
    redis = make_redis()

    asyncio.run(load_at_startup(redis, lib))

    assert asyncio.run(redis.fcall("echo", 0, "hi")) == "hi"


def test_load_at_startup_without_redis_only_warns(
    lib: Library, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    redis = make_redis()

    async def down(*_args: object, **_kwargs: object) -> None:
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis, "function_load", down)

    with caplog.at_level(logging.WARNING):
        asyncio.run(load_at_startup(redis, lib))

    assert "convertly_test" in caplog.text
    assert "load on first use" in caplog.text
