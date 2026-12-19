"""Event stream reads: ``conv:{id}:events`` and ``session:{owner}:events`` (written by the Redis functions)."""

from typing import TYPE_CHECKING, Final, cast

from redis.exceptions import ResponseError

from convertly_api.events.reader import parse_id

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_api.events.schemas import StreamEntry

# The id before every entry: what an empty stream's last id is.
NO_ENTRY: Final = "0-0"


def _entries(reply: object) -> list[StreamEntry]:
    rows = cast("list[tuple[str, dict[str, str] | None]]", reply or [])
    return [
        (str(entry_id), {str(k): str(v) for k, v in (fields or {}).items()})
        for entry_id, fields in rows
    ]


async def last_id(redis: Redis, key: str) -> str:
    """The id of the stream's newest entry; ``0-0`` for an empty or missing stream."""
    [entry] = _entries(await redis.xrevrange(key, count=1)) or [(NO_ENTRY, {})]
    return entry[0]


async def has_entry(redis: Redis, key: str, entry_id: str) -> bool:
    """Whether the stream still holds `entry_id`; False for an id that is not a stream id."""
    try:
        parse_id(entry_id)
        return bool(await redis.xrange(key, min=entry_id, max=entry_id))
    except ValueError, ResponseError:
        return False


async def read_after(redis: Redis, key: str, after: str) -> list[StreamEntry]:
    """The stream's entries newer than `after`, oldest first."""
    return _entries(await redis.xrange(key, min=f"({after}", max="+"))
