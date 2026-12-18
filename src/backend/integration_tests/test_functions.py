"""The one Redis Functions library as Redis sees it, and the Python constants of every service."""

import asyncio
import re
from typing import Any

import fakeredis
import pytest

from convertly_api import functions as api_functions
from convertly_core.infra.functions import LIBRARY, batches, conversions, files
from convertly_core.infra.functions.events import EVENTS_MAXLEN
from convertly_core.infra.functions.loader import Function, load
from convertly_scheduler import functions as scheduler_functions

# Every module that names functions of the library.
MODULES = (files, conversions, batches, api_functions, scheduler_functions)

# The functions that only delete, expire or move keys: Redis (maxmemory + noeviction) refuses a
# function without `allow-oom` before it runs, and the scheduler needs these to free memory.
ALLOW_OOM = {
    "release_file",
    "advance",
    "claim_orphan",
    "drop_stale_running",
}


def pairs(flat: list[Any]) -> dict[str, Any]:  # a raw Redis reply
    """A ``FUNCTION LIST`` reply's flat [field, value, ...] list as a dict."""
    return dict(zip(flat[::2], flat[1::2], strict=True))


@pytest.fixture(scope="module")
def listed() -> dict[str, set[str]]:
    """The library's functions as Redis lists them after loading it: name -> flags."""
    redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)

    async def scenario() -> list[list[Any]]:
        await load(redis, LIBRARY)
        return await redis.function_list()

    (library,) = asyncio.run(scenario())
    assert pairs(library)["library_name"] == LIBRARY.name
    return {pairs(f)["name"]: set(pairs(f)["flags"]) for f in pairs(library)["functions"]}


def test_redis_registers_every_function_under_its_hashed_name(listed: dict[str, set[str]]) -> None:
    assert set(listed) == {f"{name}_{LIBRARY.digest}" for name in LIBRARY.functions}


def test_every_function_has_one_python_constant() -> None:
    named = [
        value.base
        for module in MODULES
        for value in vars(module).values()
        if isinstance(value, Function)
    ]

    assert sorted(named) == sorted(LIBRARY.functions)  # none is dead, none named twice


def test_only_the_memory_freeing_functions_run_out_of_memory(listed: dict[str, set[str]]) -> None:
    allowed = {name for name, flags in listed.items() if "allow-oom" in flags}

    assert allowed == {f"{name}_{LIBRARY.digest}" for name in ALLOW_OOM}


def test_events_maxlen_in_lua_matches_python() -> None:
    match = re.search(r"local EVENTS_MAXLEN = (\d+)", LIBRARY.text)

    assert match is not None
    assert int(match.group(1)) == EVENTS_MAXLEN
    assert re.search(r"""["']MAXLEN["']\s*,\s*["']~["']\s*,\s*EVENTS_MAXLEN""", LIBRARY.text)
    assert len(re.findall(r"""["']XADD["']""", LIBRARY.text)) == 1  # every XADD uses append_event
