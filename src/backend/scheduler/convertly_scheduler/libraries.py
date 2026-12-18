"""Deleting the Redis Functions libraries of releases no service runs any more.

Every release loads its own library (``convertly_<hash>``, see
`convertly_core.infra.functions.loader`), so a deploy leaves the old one in Redis. Every cleanup
interval the scheduler deletes a ``convertly_<hash>`` library that is not its own, that no live
worker reports (``worker:{id}.functions``) and that it has seen for `GRACE_MS`: the API reports
nothing, and the grace lets the old API pods of a rolling deploy finish first. A library deleted
while an old service still calls it costs that service one reload: `call` loads it again, and
the scheduler waits another `GRACE_MS` before deleting it again. Libraries of other names are
never touched.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from redis.exceptions import ResponseError

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.items import SCAN_COUNT

if TYPE_CHECKING:
    from collections.abc import Iterable

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)

# How long a library nobody reports stays after the scheduler first saw it.
GRACE_MS: Final = 60 * 60 * 1000

# The names of this library's releases: its base and a hash (`Library.name`).
_RELEASE: Final = re.compile(rf"{re.escape(LIBRARY.base)}_[0-9a-f]{{{len(LIBRARY.digest)}}}")


def _library_names(reply: Iterable[object]) -> list[str]:
    """The ``library_name`` of every entry of a ``FUNCTION LIST`` reply (RESP2 or RESP3)."""
    names: list[str] = []
    for entry in reply:
        if isinstance(entry, dict):
            fields = {str(key): value for key, value in entry.items()}
        elif isinstance(entry, list | tuple):
            fields = {str(key): value for key, value in zip(entry[::2], entry[1::2], strict=True)}
        else:
            continue
        name = fields.get("library_name")
        if name is not None:
            names.append(name.decode() if isinstance(name, bytes) else str(name))
    return names


async def _reported(redis: Redis) -> set[str]:
    """The libraries the live workers call (``worker:{id}.functions``)."""
    reported: set[str] = set()
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        name = await redis.hget(key, "functions")
        if name is not None:
            reported.add(str(name))
    return reported


@dataclass(slots=True)
class OldLibraries:
    """When this scheduler first saw each library that nobody reports (epoch ms)."""

    first_seen: dict[str, int] = field(default_factory=dict)

    async def sweep(self, redis: Redis, *, now: int) -> list[str]:
        """Delete the old releases' libraries past their grace; the names deleted."""
        kept = {LIBRARY.name, *await _reported(redis)}
        old = [
            name
            for name in _library_names(await redis.function_list())
            if _RELEASE.fullmatch(name) and name not in kept
        ]
        self.first_seen = {name: self.first_seen.get(name, now) for name in old}
        due = [name for name, seen in self.first_seen.items() if now - seen >= GRACE_MS]
        deleted: list[str] = []
        for name in due:
            del self.first_seen[name]
            try:
                await redis.function_delete(name)
            except ResponseError as exc:
                if "not found" not in str(exc).lower():  # someone else deleted it already
                    raise
                continue
            deleted.append(name)
            logger.info(f"Deleted the functions library {name}, which no service runs any more")
        return deleted
