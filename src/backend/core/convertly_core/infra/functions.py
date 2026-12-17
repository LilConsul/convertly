"""Redis Functions libraries: Lua loaded into Redis once and called by name.

A library is one ``.lua`` file in a ``lua/`` folder that starts with ``#!lua name=<library>`` and
registers its functions with ``redis.register_function``. Every service loads the libraries it calls
at startup (`load`, ``FUNCTION LOAD REPLACE``) and calls them through `call` (``FCALL``), which
loads the function's library again and retries once when Redis no longer has it (an empty volume,
a ``FUNCTION FLUSH``). Redis keeps loaded functions in the AOF, so a restart does not lose them.

A `Function` names its library, so a caller never says which library to load: `Library.function`
refuses a name the library does not register, at import time.

Core never depends on Redis at run time: the client is the caller's, ``redis`` is imported for
type checking and, in `call`, only once a client raised.
"""

import logging
import re
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

# The first line of every library file: ``#!lua name=<library>``.
_HEADER: Final = "#!lua name="

# How a library registers a function: ``redis.register_function{function_name = '<name>', ...}``.
_REGISTERED: Final = re.compile(r"function_name\s*=\s*'([A-Za-z0-9_]+)'")

# What Redis (and fakeredis) answers to ``FCALL`` of a function no library registers.
_MISSING: Final = "Function not found"


@dataclass(frozen=True, slots=True)
class Library:
    """A Redis Functions library: its name (from the header) and its Lua text."""

    name: str
    text: str

    @property
    def registered(self) -> frozenset[str]:
        """The names of the functions the library registers."""
        return frozenset(_REGISTERED.findall(self.text))

    def function(self, name: str) -> Function:
        """The function `name` of this library.

        Raises:
            ValueError: The library registers no function `name`.
        """
        if name not in self.registered:
            raise ValueError(f"Library {self.name} registers no function {name!r}")
        return Function(library=self, name=name)


@dataclass(frozen=True, slots=True)
class Function:
    """One function of a `Library`: what `call` runs."""

    library: Library
    name: str


def parse_library(text: str) -> Library:
    """The library in `text`, named by its ``#!lua name=<library>`` first line.

    Raises:
        ValueError: The first line is not that header.
    """
    first = text.split("\n", 1)[0].strip()
    if not first.startswith(_HEADER) or not first.removeprefix(_HEADER):
        raise ValueError(f"A library must start with '{_HEADER}<library>', not {first!r}")
    return Library(name=first.removeprefix(_HEADER), text=text)


def read_library(package: str, file: str) -> Library:
    """The library in ``lua/{file}`` of `package`."""
    return parse_library((files(package) / "lua" / file).read_text(encoding="utf-8"))


def is_missing_function(exc: BaseException) -> bool:
    """Whether `exc` is Redis saying the called function is not loaded."""
    return _MISSING in str(exc)


async def load(redis: Redis, *libraries: Library) -> None:
    """Load (or replace) each of `libraries` in Redis."""
    for library in libraries:
        await redis.function_load(library.text, replace=True)


async def load_at_startup(redis: Redis, *libraries: Library) -> None:
    """Load `libraries` as a service starts; when Redis cannot be reached, log it and go on.

    `call` loads a missing library itself, so a Redis that comes up later still works, and a
    service that answers 503 while Redis is down still starts.
    """
    from redis.exceptions import ConnectionError, TimeoutError  # noqa: A004 - only a caller with a client gets here

    try:
        await load(redis, *libraries)
    except ConnectionError, TimeoutError:
        names = ", ".join(library.name for library in libraries)
        logger.warning(
            f"Could not load the Redis functions ({names}) at startup; they load on first use"
        )


async def call(redis: Redis, function: Function, keys: Sequence[str], argv: Sequence[str]) -> Any:
    """``FCALL`` `function` with `keys` and `argv`; what it returns.

    When Redis no longer has the function, its library is loaded again and the call made once
    more; any other error, or a second miss, is raised.
    """
    from redis.exceptions import ResponseError

    try:
        return await redis.fcall(function.name, len(keys), *keys, *argv)
    except ResponseError as exc:
        if not is_missing_function(exc):
            raise
    await load(redis, function.library)
    return await redis.fcall(function.name, len(keys), *keys, *argv)
