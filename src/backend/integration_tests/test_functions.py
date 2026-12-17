"""The three Redis Functions libraries together: function names are global in Redis."""

import asyncio
import re
from typing import Any

import fakeredis
import pytest

from convertly_api.functions import API
from convertly_core.infra.functions import Library, load
from convertly_core.infra.scripts import EVENTS_MAXLEN, STATE
from convertly_scheduler.functions import SCHEDULER

LIBRARIES = (STATE, API, SCHEDULER)

# The functions that only delete, expire or move keys: Redis (maxmemory + noeviction) refuses a
# function without `allow-oom` before it runs, and the scheduler needs these to free memory.
ALLOW_OOM = {
    "release_file",
    "renew_lock",
    "release_lock",
    "advance",
    "claim_orphan",
    "drop_stale_running",
}


def pairs(flat: list[Any]) -> dict[str, Any]:  # a raw Redis reply
    """A ``FUNCTION LIST`` reply's flat [field, value, ...] list as a dict."""
    return dict(zip(flat[::2], flat[1::2], strict=True))


@pytest.fixture(scope="module")
def listed() -> dict[str, dict[str, set[str]]]:
    """Each library's functions as Redis lists them after one load of all three: name -> flags."""
    redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)

    async def scenario() -> list[list[Any]]:
        # Loading fails when two libraries register the same function name.
        await load(redis, *LIBRARIES)
        return await redis.function_list()

    return {
        pairs(library)["library_name"]: {
            pairs(f)["name"]: set(pairs(f)["flags"]) for f in pairs(library)["functions"]
        }
        for library in asyncio.run(scenario())
    }


@pytest.mark.parametrize("library", LIBRARIES, ids=lambda library: library.name)
def test_each_library_registers_what_python_reads_from_it(
    listed: dict[str, dict[str, set[str]]], library: Library
) -> None:
    assert set(listed[library.name]) == library.registered


def test_function_names_are_unique_across_libraries(listed: dict[str, dict[str, set[str]]]) -> None:
    names = [name for functions in listed.values() for name in functions]

    assert len(names) == len(set(names)) == 31


def test_only_the_memory_freeing_functions_run_out_of_memory(
    listed: dict[str, dict[str, set[str]]],
) -> None:
    allowed = {
        name
        for functions in listed.values()
        for name, flags in functions.items()
        if "allow-oom" in flags
    }

    assert allowed == ALLOW_OOM


def test_events_maxlen_in_lua_matches_python() -> None:
    match = re.search(r"local EVENTS_MAXLEN = (\d+)", STATE.text)

    assert match is not None
    assert int(match.group(1)) == EVENTS_MAXLEN
    assert "MAXLEN', '~', EVENTS_MAXLEN" in STATE.text  # every XADD goes through append_event
    assert STATE.text.count("'XADD'") == 1
