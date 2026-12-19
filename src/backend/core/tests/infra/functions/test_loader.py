import asyncio
import logging
from typing import TYPE_CHECKING, Any

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import OutOfMemoryError, ResponseError

from convertly_core.infra.functions import loader
from convertly_core.infra.functions.loader import (
    Args,
    Function,
    Library,
    build_library,
    call,
    call_many,
    is_loaded,
    load,
    load_at_startup,
)

if TYPE_CHECKING:
    from pathlib import Path

GROUPS = ("first", "second")

# A library folder: two groups, each with its helpers and its functions; the second group's
# function calls a helper of the first.
TEST_FILES = {
    "first/helpers.lua": "local function first(argv) return argv[1] end\n",
    "first/echo.lua": (
        "redis.register_function{function_name = 'echo', callback = function(KEYS, ARGV)\n"
        "  return first(ARGV)\n"
        "end}\n"
    ),
    "second/helpers.lua": "local function shout(argv) return string.upper(first(argv)) end\n",
    "second/boom.lua": (
        "redis.register_function{function_name = 'boom', callback = function(KEYS, ARGV)\n"
        "  return redis.error_reply('boom')\n"
        "end}\n"
    ),
    "second/loud.lua": (
        "redis.register_function{function_name = 'loud', callback = function(KEYS, ARGV)\n"
        "  return shout(ARGV)\n"
        "end}\n"
    ),
}


def echo_args(text: str) -> Args:
    return [], [text]


def no_args() -> Args:
    return [], []


def make_redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


def make_folder(tmp_path: Path, sources: dict[str, str]) -> Path:
    folder = tmp_path / "lua"
    for name, text in sources.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def build(tmp_path: Path, sources: dict[str, str] = TEST_FILES) -> Library:
    return build_library("test", make_folder(tmp_path, sources), GROUPS)


@pytest.fixture
def lib(tmp_path: Path) -> Library:
    return build(tmp_path)


@pytest.fixture
def echo(lib: Library) -> Function[[str], str]:
    return lib.function("echo", args=echo_args, result=str)


@pytest.fixture
def loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The library of every ``FUNCTION LOAD`` the loader sends; the libraries are still loaded."""
    seen: list[str] = []
    real = fakeredis.FakeAsyncRedis.function_load

    async def counting(self: fakeredis.FakeAsyncRedis, code: str, *args: Any, **kwargs: Any) -> Any:
        seen.append(code.splitlines()[0].removeprefix("#!lua name="))
        return await real(self, code, *args, **kwargs)

    monkeypatch.setattr(fakeredis.FakeAsyncRedis, "function_load", counting)
    return seen


def test_build_library_joins_every_groups_helpers_then_the_functions(lib: Library) -> None:
    lines = lib.text.splitlines()

    assert lines[0] == f"#!lua name=test_{lib.digest}"
    marks = [line for line in lines if line.startswith("-- file: ")]
    assert marks == [
        "-- file: first/helpers.lua",
        "-- file: second/helpers.lua",
        "-- file: first/echo.lua",
        "-- file: second/boom.lua",
        "-- file: second/loud.lua",
    ]


def test_the_library_and_its_functions_carry_the_hash_of_the_text(lib: Library) -> None:
    assert len(lib.digest) == 8
    assert lib.name == f"test_{lib.digest}"
    assert lib.functions == {"echo", "boom", "loud"}
    assert f"function_name = 'echo_{lib.digest}'" in lib.text
    assert lib.function("echo", args=echo_args, result=str).name == f"echo_{lib.digest}"


def test_a_change_to_any_file_changes_the_hash(tmp_path: Path, lib: Library) -> None:
    changed = TEST_FILES | {"first/helpers.lua": "local function first(argv) return argv[2] end\n"}

    assert build(tmp_path / "changed", changed).digest != lib.digest
    assert build(tmp_path / "same").digest == lib.digest


def test_build_library_ignores_other_files(tmp_path: Path) -> None:
    library = build(tmp_path, TEST_FILES | {"first/README.md": "# notes"})

    assert "notes" not in library.text


def test_a_comment_naming_a_function_registers_nothing(tmp_path: Path) -> None:
    commented = "-- redis.register_function{function_name = 'ghost', ...}\n"
    sources = TEST_FILES | {"first/echo.lua": commented + TEST_FILES["first/echo.lua"]}

    with pytest.raises(
        ValueError, match=r"first/echo\.lua of library test must register only echo"
    ):
        build(tmp_path, sources)


@pytest.mark.parametrize(
    ("sources", "message"),
    [
        (TEST_FILES | {"third/x.lua": ""}, "folders that are no group: \\['third'\\]"),
        (
            {name: text for name, text in TEST_FILES.items() if name.startswith("first/")},
            "No such file|cannot find|Group second",
        ),
        (
            TEST_FILES | {"first/helpers.lua": TEST_FILES["first/echo.lua"]},
            "first/helpers.lua of library test must not register",
        ),
        (
            TEST_FILES | {"first/other.lua": TEST_FILES["first/echo.lua"]},
            "first/other.lua of library test must register only other",
        ),
        (
            TEST_FILES
            | {"first/echo.lua": TEST_FILES["first/echo.lua"] + TEST_FILES["second/boom.lua"]},
            "first/echo.lua of library test must register only echo",
        ),
        (
            TEST_FILES | {"first/boom.lua": TEST_FILES["second/boom.lua"]},
            "registers a function name twice",
        ),
    ],
    ids=[
        "unknown-group",
        "missing-group",
        "helper-registers",
        "wrong-name",
        "two-functions",
        "twice",
    ],
)
def test_build_library_refuses_a_malformed_folder(
    tmp_path: Path, sources: dict[str, str], message: str
) -> None:
    with pytest.raises((ValueError, OSError), match=message):
        build(tmp_path, sources)


def test_build_library_refuses_an_empty_group(tmp_path: Path) -> None:
    folder = make_folder(tmp_path, TEST_FILES)
    (folder / "first" / "helpers.lua").unlink()
    (folder / "first" / "echo.lua").unlink()

    with pytest.raises(ValueError, match="Group first of library test has no Lua file"):
        build_library("test", folder, GROUPS)


def test_functions_see_the_helpers_of_every_earlier_group(lib: Library) -> None:
    loud = lib.function("loud", args=echo_args, result=str)

    assert asyncio.run(loud(make_redis(), "hi")) == "HI"


def test_a_function_builds_its_arguments_and_reads_its_reply(lib: Library) -> None:
    length = lib.function("echo", args=echo_args, result=len)

    assert asyncio.run(length(make_redis(), "four")) == 4


def test_a_function_the_library_does_not_register_is_refused(lib: Library) -> None:
    with pytest.raises(ValueError, match="registers no function 'missing'"):
        lib.function("missing", args=no_args, result=str)


def test_load_loads_only_a_library_redis_lacks(lib: Library, loads: list[str]) -> None:
    redis = make_redis()

    assert asyncio.run(load(redis, lib)) is True
    assert asyncio.run(load(redis, lib)) is False
    assert asyncio.run(is_loaded(redis, lib)) is True
    assert loads == [lib.name]


def test_load_lets_two_releases_live_side_by_side(tmp_path: Path, lib: Library) -> None:
    redis = make_redis()
    other = build(
        tmp_path / "other",
        TEST_FILES | {"first/helpers.lua": "local function first(argv) return 'old' end\n"},
    )
    asyncio.run(load(redis, lib))
    asyncio.run(load(redis, other))

    assert asyncio.run(lib.function("echo", args=echo_args, result=str)(redis, "hi")) == "hi"
    assert asyncio.run(other.function("echo", args=echo_args, result=str)(redis, "hi")) == "old"


def test_load_of_a_library_another_service_loaded_in_between(
    lib: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    redis = make_redis()
    asyncio.run(load(redis, lib))

    async def missing(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(loader, "is_loaded", missing)

    assert asyncio.run(load(redis, lib)) is False  # "already exists" is no error


def test_call_loads_a_missing_library_and_retries(
    echo: Function[[str], str], loads: list[str]
) -> None:
    redis = make_redis()

    assert asyncio.run(echo(redis, "hi")) == "hi"
    assert loads == [echo.library.name]


def test_call_recovers_after_function_flush_with_a_warning(
    echo: Function[[str], str], caplog: pytest.LogCaptureFixture
) -> None:
    redis = make_redis()
    asyncio.run(load(redis, echo.library))
    asyncio.run(redis.function_flush())

    with caplog.at_level(logging.WARNING):
        assert asyncio.run(echo(redis, "hi")) == "hi"

    assert f"Redis had lost the functions library {echo.library.name}" in caplog.text


def test_callers_that_miss_at_once_load_the_library_once(
    echo: Function[[str], str], loads: list[str]
) -> None:
    redis = make_redis()

    async def many() -> list[str]:
        return await asyncio.gather(*(echo(redis, str(n)) for n in range(5)))

    assert asyncio.run(many()) == ["0", "1", "2", "3", "4"]
    assert loads == [echo.library.name]


def test_call_does_not_reload_a_loaded_library(
    echo: Function[[str], str], loads: list[str]
) -> None:
    redis = make_redis()
    asyncio.run(load(redis, echo.library))
    loads.clear()

    assert asyncio.run(call(redis, echo, ["k"], ["hi"])) == "hi"
    assert loads == []


def test_call_raises_a_function_error_without_reloading(lib: Library, loads: list[str]) -> None:
    redis = make_redis()
    asyncio.run(load(redis, lib))
    loads.clear()

    with pytest.raises(ResponseError, match="boom"):
        asyncio.run(lib.function("boom", args=no_args, result=str)(redis))
    assert loads == []


def test_call_gives_up_after_one_retry(lib: Library, loads: list[str]) -> None:
    # A function the library does not register (built by hand: `function` refuses it), so the
    # reload cannot help.
    redis = make_redis()
    missing = Function(library=lib, base="missing", args=no_args, result=str)

    with pytest.raises(ResponseError, match="Function not found"):
        asyncio.run(missing(redis))
    assert loads == [lib.name]


def test_call_many_runs_every_call_in_order(echo: Function[[str], str]) -> None:
    redis = make_redis()

    assert asyncio.run(call_many(redis, echo, [echo_args("a"), echo_args("b")])) == ["a", "b"]


def test_call_many_reloads_a_lost_library_and_runs_them_again(
    echo: Function[[str], str], loads: list[str]
) -> None:
    redis = make_redis()
    asyncio.run(load(redis, echo.library))
    asyncio.run(redis.function_flush())
    loads.clear()

    assert asyncio.run(call_many(redis, echo, [echo_args("a"), echo_args("b")])) == ["a", "b"]
    assert loads == [echo.library.name]


def test_call_many_raises_a_function_error(lib: Library) -> None:
    redis = make_redis()
    boom = lib.function("boom", args=no_args, result=str)

    with pytest.raises(ResponseError, match="boom"):
        asyncio.run(call_many(redis, boom, [no_args()]))


def test_load_at_startup_loads_the_library(echo: Function[[str], str]) -> None:
    redis = make_redis()

    asyncio.run(load_at_startup(redis, echo.library))

    assert asyncio.run(redis.fcall(echo.name, 0, "hi")) == "hi"


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (RedisConnectionError("down"), "Could not reach Redis"),
        (OutOfMemoryError("command not allowed when used memory > 'maxmemory'."), "out of memory"),
    ],
    ids=["down", "out-of-memory"],
)
def test_load_at_startup_only_warns_when_redis_cannot_take_it(
    lib: Library,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    message: str,
) -> None:
    redis = make_redis()

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(redis, "function_load", refuse)

    with caplog.at_level(logging.WARNING):
        asyncio.run(load_at_startup(redis, lib))

    assert message in caplog.text
    assert lib.name in caplog.text
    assert "loads on first use" in caplog.text


def test_load_at_startup_with_the_library_loaded_sends_no_load(
    lib: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With Redis full, FUNCTION LOAD is refused; a library already there is never loaded again.
    redis = make_redis()
    asyncio.run(load(redis, lib))

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")

    monkeypatch.setattr(redis, "function_load", refuse)

    asyncio.run(load_at_startup(redis, lib))  # no error, no warning needed
