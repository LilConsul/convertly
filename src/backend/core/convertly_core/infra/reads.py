"""Reading conversion records back from Redis, shared by the API and the scheduler.

Core never depends on Redis at run time: the caller passes its own client, so `redis` is only
imported for type checking.
"""

import logging
from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord, RecordError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)


def _decoded(conv_id: str, row: Mapping[bytes | str, bytes | str]) -> ConversionRecord | None:
    if not row:
        return None
    try:
        return ConversionRecord.from_hash(
            conv_id, {str(field): str(value) for field, value in row.items()}
        )
    except RecordError:
        logger.exception(f"Conversion {conv_id} has a malformed record")
        return None


async def load_conversion(redis: Redis, conv_id: str) -> ConversionRecord | None:
    """The conversion `conv_id`; None when its hash is gone or malformed (logged)."""
    return _decoded(conv_id, await redis.hgetall(keys.conv(conv_id)))


async def load_conversions(redis: Redis, conv_ids: Sequence[str]) -> list[ConversionRecord | None]:
    """The conversions with these ids, in order, in one round trip.

    None for one whose hash is gone or malformed (logged), as `load_conversion`.
    """
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in conv_ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    return [_decoded(conv_id, row) for conv_id, row in zip(conv_ids, rows, strict=True)]
