"""Reading conversion and batch records back from Redis, shared by the API and the scheduler.

Core never depends on Redis at run time: the caller passes its own client, so `redis` is only
imported for type checking.
"""

import logging
from typing import TYPE_CHECKING

from convertly_core.infra import keys
from convertly_core.infra.records import BatchRecord, ConversionRecord, RecordError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from redis.asyncio import Redis

logger = logging.getLogger(__name__)


def _decoded[R: (ConversionRecord, BatchRecord)](
    model: type[R], record_id: str, row: Mapping[bytes | str, bytes | str]
) -> R | None:
    if not row:
        return None
    try:
        return model.from_hash(record_id, {str(field): str(value) for field, value in row.items()})
    except RecordError:
        logger.exception(f"{model.__name__} {record_id} is malformed")
        return None


async def _load_one[R: (ConversionRecord, BatchRecord)](
    redis: Redis, model: type[R], key: Callable[[str], str], record_id: str
) -> R | None:
    return _decoded(model, record_id, await redis.hgetall(key(record_id)))


async def _load_many[R: (ConversionRecord, BatchRecord)](
    redis: Redis, model: type[R], key: Callable[[str], str], record_ids: Sequence[str]
) -> list[R | None]:
    async with redis.pipeline(transaction=False) as pipe:
        for record_id in record_ids:
            pipe.hgetall(key(record_id))
        rows = await pipe.execute()
    return [
        _decoded(model, record_id, row) for record_id, row in zip(record_ids, rows, strict=True)
    ]


async def load_conversion(redis: Redis, conv_id: str) -> ConversionRecord | None:
    """The conversion `conv_id`; None when its hash is gone or malformed (logged)."""
    return await _load_one(redis, ConversionRecord, keys.conv, conv_id)


async def load_conversions(redis: Redis, conv_ids: Sequence[str]) -> list[ConversionRecord | None]:
    """The conversions with these ids, in order, in one round trip; None as `load_conversion`."""
    return await _load_many(redis, ConversionRecord, keys.conv, conv_ids)


async def load_batch(redis: Redis, batch_id: str) -> BatchRecord | None:
    """The batch `batch_id`; None when its hash is gone or malformed (logged)."""
    return await _load_one(redis, BatchRecord, keys.batch, batch_id)


async def load_batches(redis: Redis, batch_ids: Sequence[str]) -> list[BatchRecord | None]:
    """The batches with these ids, in order, in one round trip; None as `load_batch`."""
    return await _load_many(redis, BatchRecord, keys.batch, batch_ids)
