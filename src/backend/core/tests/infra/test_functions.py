import asyncio
import logging
from typing import TYPE_CHECKING

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from convertly_core.infra import functions
from convertly_core.infra.functions import (
    Function,
    Library,
    build_library,
    call,
    load,
    load_at_startup,
)

if TYPE_CHECKING:
    from pathlib import Path

# A library folder: the helpers, and one file per function.
TEST_FILES = {
    "helpers.lua": "local function first(argv) return argv[1] end\n",
    "echo.lua": (
        "redis.register_function{function_name = 'echo', callback = function(KEYS, ARGV)\n"
        "  return first(ARGV)\n"
        "end}\n"
    ),
    "boom.lua": (
        "redis.register_function{function_name = 'boom', callback = function(KEYS, ARGV)\n"
        "  return redis.error_reply('boom')\n"
        "end}\n"
    ),
}


def make_redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


def make_folder(tmp_path: Path, sources: dict[str, str]) -> Path:
    folder = tmp_path / "convertly_test"
    folder.mkdir()
    for name, text in sources.items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def lib(tmp_path: Path) -> Library:
    return build_library("convertly_test", make_folder(tmp_path, TEST_FILES))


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


def test_build_library_joins_the_helpers_then_the_functions(lib: Library) -> None:
    lines = lib.text.splitlines()

    assert lib.name == "convertly_test"
    assert lines[0] == "#!lua name=convertly_test"
    marks = [line for line in lines if line.startswith("-- file: ")]
    assert marks == ["-- file: helpers.lua", "-- file: boom.lua", "-- file: echo.lua"]


def test_build_library_ignores_other_files(tmp_path: Path) -> None:
    folder = make_folder(tmp_path, TEST_FILES | {"README.md": "# notes"})

    assert "notes" not in build_library("convertly_test", folder).text


def test_build_library_without_helpers(tmp_path: Path) -> None:
    sources = {name: text for name, text in TEST_FILES.items() if name == "boom.lua"}

    library = build_library("convertly_test", make_folder(tmp_path, sources))

    assert library.registered == {"boom"}


@pytest.mark.parametrize(
    ("sources", "message"),
    [
        ({"helpers.lua": TEST_FILES["helpers.lua"]}, "has no function file"),
        (
            {"helpers.lua": TEST_FILES["echo.lua"], "boom.lua": TEST_FILES["boom.lua"]},
            "must not register",
        ),
        (
            {"other.lua": TEST_FILES["echo.lua"]},
            "other.lua of library convertly_test must register",
        ),
        ({"echo.lua": TEST_FILES["echo.lua"] + TEST_FILES["boom.lua"]}, "exactly its own function"),
    ],
    ids=["no-functions", "helper-registers", "wrong-name", "two-functions"],
)
def test_build_library_refuses_a_malformed_folder(
    tmp_path: Path, sources: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        build_library("convertly_test", make_folder(tmp_path, sources))


def test_functions_see_the_helpers(lib: Library) -> None:
    assert asyncio.run(call(make_redis(), lib.function("echo"), [], ["hi"])) == "hi"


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
