"""Loading a Redis Functions library and calling its functions.

A library is one ``lua/`` folder of group folders (``common/``, ``events/``, ...), each with an
optional ``helpers.lua`` (the ``local function`` declarations the functions share) and one
``<function>.lua`` per function, which registers exactly that function with
``redis.register_function``. `build_library` joins them into the one text Redis loads: every
group's helpers first, in the order of the groups, so a helper sees those of earlier groups,
then every function file; each part is marked ``-- file: <group>/<file>``.

The library and every function carry a short hash of that text (``convertly_3f9a1c2b``,
``start_3f9a1c2b``), so two releases never share a name: while a deploy rolls, an old service
calls its own code and a new one the new code, and nothing is ever replaced. `load` loads the
library only when Redis does not have it yet (``FUNCTION LIST``), so a restart with a full Redis
loads nothing, and the scheduler deletes the libraries of releases no service runs any more
(`convertly_scheduler.libraries`).

Every service loads the library at startup (`load_at_startup`) and calls its functions with
`Function.__call__` (or `call`, ``FCALL``), which loads the library again and retries once when
Redis no longer has it (an empty volume, a ``FUNCTION FLUSH``); `call_many` does the same for a
pipeline of calls.

A `Function` names its library, its argument builder and how to read its reply, so a caller
passes typed arguments and gets a typed result: ``await START(redis, conv, attempt=1, ...)``.
`Library.function` refuses a name the library does not register, at import time.

Core never depends on Redis at run time: the client is the caller's, ``redis`` is imported for
type checking and, in the functions that talk to Redis, only once a client is in hand.
"""

import asyncio
import hashlib
import logging
import re
import weakref
from dataclasses import dataclass, field
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from importlib.resources.abc import Traversable

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

type Args = tuple[list[str], list[str]]
"""What a function is called with: its ``KEYS`` and its ``ARGV``."""

# The file of a group folder that holds its helpers.
_HELPERS: Final = "helpers.lua"

# A function file registers its function at the start of a line. StyLua formats the table
# constructor on multiple lines; a comment never matches.
_REGISTERED: Final = re.compile(
    r"""^redis\.register_function\s*\(?\s*\{\s*function_name = ["'](\w+)["']""", re.MULTILINE
)

# How many hex digits of the text's SHA-256 a library's and its functions' names carry.
_DIGEST_LENGTH: Final = 8

# What Redis (and fakeredis) answers to ``FCALL`` of a function no library registers.
_MISSING: Final = "Function not found"

# What Redis answers to ``FUNCTION LOAD`` of a library it already has.
_EXISTS: Final = "already exists"


@dataclass(frozen=True, slots=True)
class Library:
    """A Redis Functions library: the Lua text Redis loads and what it registers.

    Attributes:
        base: The name without the hash (``convertly``).
        digest: The hash of the text, which the library's and every function's name end with.
        text: The text Redis loads.
        functions: The registered functions' names, without the hash.
    """

    base: str
    digest: str
    text: str
    functions: frozenset[str]

    @property
    def name(self) -> str:
        """The library's name in Redis: ``<base>_<digest>``."""
        return f"{self.base}_{self.digest}"

    def function[**P, R](
        self, name: str, *, args: Callable[P, Args], result: Callable[[Any], R]
    ) -> Function[P, R]:
        """The function `name` of this library, built with `args` and read with `result`.

        Raises:
            ValueError: The library registers no function `name`.
        """
        if name not in self.functions:
            raise ValueError(f"Library {self.base} registers no function {name!r}")
        return Function(library=self, base=name, args=args, result=result)


@dataclass(frozen=True, slots=True)
class Function[**P, R]:
    """One function of a `Library`: how to build its arguments and read its reply.

    Attributes:
        library: The library that registers it.
        base: Its name without the hash (``start``), its file's name.
        args: Builds its ``KEYS`` and ``ARGV`` from the caller's arguments.
        result: Turns Redis's reply into what the caller gets.
    """

    library: Library
    base: str
    args: Callable[P, Args] = field(repr=False)
    result: Callable[[Any], R] = field(repr=False)

    @property
    def name(self) -> str:
        """The function's name in Redis: ``<base>_<digest>``."""
        return f"{self.base}_{self.library.digest}"

    async def __call__(self, redis: Redis, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run the function with the arguments `args` builds from `args` and `kwargs`."""
        keys, argv = self.args(*args, **kwargs)
        return self.result(await call(redis, self, keys, argv))


def build_library(base: str, folder: Traversable, groups: Sequence[str]) -> Library:
    """The library `base` from the group folders `groups` of `folder`, in that order.

    Raises:
        ValueError: `folder` has a folder that is not a group, a group has no Lua file, a
            ``helpers.lua`` registers a function, a function file does not register exactly the
            function it is named after, or two groups have a function of the same name.
    """
    unknown = {entry.name for entry in folder.iterdir() if entry.is_dir()} - set(groups)
    if unknown:
        raise ValueError(f"Library {base} has folders that are no group: {sorted(unknown)}")
    helpers: list[str] = []
    bodies: list[str] = []
    names: list[str] = []
    for group in groups:
        sources = {
            entry.name: entry.read_text(encoding="utf-8")
            for entry in (folder / group).iterdir()
            if entry.is_file() and entry.name.endswith(".lua")
        }
        helper = sources.pop(_HELPERS, None)
        if helper is None and not sources:
            raise ValueError(f"Group {group} of library {base} has no Lua file")
        if helper is not None:
            if "register_function" in helper:
                raise ValueError(f"{group}/{_HELPERS} of library {base} must not register one")
            helpers.append(f"-- file: {group}/{_HELPERS}\n{helper}")
        for file, text in sorted(sources.items()):
            name = file.removesuffix(".lua")
            if text.count("register_function") != 1 or _REGISTERED.findall(text) != [name]:
                raise ValueError(f"{group}/{file} of library {base} must register only {name}")
            bodies.append(f"-- file: {group}/{file}\n{text}")
            names.append(name)
    if len(set(names)) != len(names):
        raise ValueError(f"Library {base} registers a function name twice: {sorted(names)}")
    body = "\n".join([*helpers, *bodies])
    digest = hashlib.sha256(body.encode()).hexdigest()[:_DIGEST_LENGTH]
    hashed = _REGISTERED.sub(lambda match: f"{match[0][:-1]}_{digest}{match[0][-1]}", body)
    return Library(
        base=base,
        digest=digest,
        text=f"#!lua name={base}_{digest}\n{hashed}",
        functions=frozenset(names),
    )


def read_library(package: str, base: str, groups: Sequence[str]) -> Library:
    """The library `base` from the ``lua/`` folder of `package` (see `build_library`)."""
    return build_library(base, files(package) / "lua", groups)


def is_missing_function(exc: BaseException) -> bool:
    """Whether `exc` is Redis saying the called function is not loaded."""
    return _MISSING in str(exc)


async def is_loaded(redis: Redis, library: Library) -> bool:
    """Whether Redis has `library` (this release's text: the name carries its hash)."""
    return bool(await redis.function_list(library=library.name))


async def load(redis: Redis, library: Library) -> bool:
    """Load `library` unless Redis has it already: True when this call loaded it.

    ``FUNCTION LOAD`` is refused when Redis is out of memory (``maxmemory`` with
    ``noeviction``), so a library Redis already has is never loaded again.
    """
    from redis.exceptions import ResponseError

    if await is_loaded(redis, library):
        return False
    try:
        await redis.function_load(library.text)
    except ResponseError as exc:
        if _EXISTS not in str(exc):  # another service loaded it in between
            raise
        return False
    return True


async def load_at_startup(redis: Redis, library: Library) -> None:
    """Load `library` as a service starts; when Redis cannot take it, log it and go on.

    `call` loads a missing library itself, so a Redis that comes up later, or frees memory
    later, still works, and a service that answers 503 while Redis is down still starts.
    """
    from redis.exceptions import ConnectionError, OutOfMemoryError, TimeoutError  # noqa: A004 - only a caller with a client gets here

    try:
        await load(redis, library)
    except ConnectionError, TimeoutError:
        logger.warning(
            f"Could not reach Redis to load the functions library {library.name} at startup;"
            " it loads on first use"
        )
    except OutOfMemoryError:
        logger.warning(
            f"Redis is out of memory and refused the functions library {library.name} at"
            " startup; it loads on first use"
        )


# One lock per event loop and library, so the callers that all miss after a flush load it once.
_RELOADS: Final[weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]] = (
    weakref.WeakKeyDictionary()
)


async def reload(redis: Redis, library: Library) -> None:
    """Load `library` again after a call missed it, once per process however many missed.

    Redis losing its functions means it probably lost its data too (a flush, an empty volume),
    so loading them again is logged as a warning.
    """
    locks = _RELOADS.setdefault(asyncio.get_running_loop(), {})
    async with locks.setdefault(library.name, asyncio.Lock()):
        if await load(redis, library):
            logger.warning(
                f"Redis had lost the functions library {library.name} (a FUNCTION FLUSH or an"
                " empty volume?); loaded it again"
            )


async def call(
    redis: Redis, function: Function[..., Any], keys: Sequence[str], argv: Sequence[str]
) -> Any:
    """``FCALL`` `function` with `keys` and `argv`; Redis's reply, as it is.

    When Redis no longer has the function, its library is loaded again (`reload`) and the call
    made once more; any other error, or a second miss, is raised.
    """
    from redis.exceptions import ResponseError

    try:
        return await redis.fcall(function.name, len(keys), *keys, *argv)
    except ResponseError as exc:
        if not is_missing_function(exc):
            raise
    await reload(redis, function.library)
    return await redis.fcall(function.name, len(keys), *keys, *argv)


async def call_many[R](redis: Redis, function: Function[..., R], calls: Iterable[Args]) -> list[R]:
    """``FCALL`` `function` once per ``(KEYS, ARGV)`` of `calls`, in one pipeline (no transaction).

    The replies, read with `function.result`, in order. When Redis lost the library, it is
    loaded again and every call made again, so `function` must change nothing the second time
    it runs.
    """
    from redis.exceptions import ResponseError

    batch = list(calls)
    try:
        return await _pipeline(redis, function, batch)
    except ResponseError as exc:
        if not is_missing_function(exc):
            raise
    await reload(redis, function.library)
    return await _pipeline(redis, function, batch)


async def _pipeline[R](redis: Redis, function: Function[..., R], calls: list[Args]) -> list[R]:
    async with redis.pipeline(transaction=False) as pipe:
        for keys, argv in calls:
            pipe.fcall(function.name, len(keys), *keys, *argv)
        replies = await pipe.execute()
    return [function.result(reply) for reply in replies]
