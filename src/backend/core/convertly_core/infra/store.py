"""Records read from Redis and files released, shared by the API, the worker and the scheduler.

The one place every service loads records: never a copy in a service. A record whose hash is
gone, or that no longer parses (logged), loads as None: callers treat both alike. Core never
depends on Redis at run time: the caller passes its own client, so `redis` is only imported for
type checking.
"""

import logging
from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.records import (
    BatchRecord,
    ConversionRecord,
    FileRecord,
    RecordError,
    _Record,
)
from convertly_core.infra.scripts import RELEASE_FILE, release_file_args

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)


async def _load[R: _Record](
    redis: Redis, ids: Sequence[str], key: Callable[[str], str], record: type[R]
) -> list[R | None]:
    """The records with these ids, in order, in one round trip."""
    async with redis.pipeline(transaction=False) as pipe:
        for record_id in ids:
            pipe.hgetall(key(record_id))
        rows = await pipe.execute()
    found: list[R | None] = []
    for record_id, row in zip(ids, rows, strict=True):
        try:
            found.append(
                record.from_hash(record_id, {str(k): str(v) for k, v in row.items()})
                if row
                else None
            )
        except RecordError:
            logger.exception(f"{record.__name__} {record_id} is malformed")
            found.append(None)
    return found


async def load_files(redis: Redis, file_ids: Sequence[str]) -> list[FileRecord | None]:
    """The files with these ids, in order; None for one gone or malformed."""
    return await _load(redis, file_ids, keys.file, FileRecord)


async def load_file(redis: Redis, file_id: str) -> FileRecord | None:
    """The file, or None when it is gone or malformed."""
    return (await load_files(redis, [file_id]))[0]


async def load_batches(redis: Redis, batch_ids: Sequence[str]) -> list[BatchRecord | None]:
    """The batches with these ids, in order; None for one gone or malformed."""
    return await _load(redis, batch_ids, keys.batch, BatchRecord)


async def load_batch(redis: Redis, batch_id: str) -> BatchRecord | None:
    """The batch, or None when it is gone or malformed."""
    return (await load_batches(redis, [batch_id]))[0]


async def load_conversions(redis: Redis, conv_ids: Sequence[str]) -> list[ConversionRecord | None]:
    """The conversions with these ids, in order; None for one gone or malformed."""
    return await _load(redis, conv_ids, keys.conv, ConversionRecord)


async def load_conversion(redis: Redis, conv_id: str) -> ConversionRecord | None:
    """The conversion, or None when it is gone or malformed."""
    return (await load_conversions(redis, [conv_id]))[0]


async def release_files(redis: Redis, files: Iterable[FileRecord], *, now: int) -> None:
    """Drop the owner's reference to each file (`RELEASE_FILE`); a pinned one stays to expire."""
    for file in files:
        script_keys, argv = release_file_args(
            file.id, owner=file.owner, sha256=file.sha256, now=now
        )
        await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)
