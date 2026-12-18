"""Conversion records in Redis: ``conv:{id}``, its owner index and the source file's pins.

Key names come from `convertly_core.infra.keys` and the hash encoding from
`convertly_core.infra.records`, shared with the worker. Creating a conversion pins its source
file and queues it on its session's pending list in the same Redis function, so Redis applies it
all at once.
"""

from typing import TYPE_CHECKING

from convertly_api.functions import CLAIM_IDEMPOTENCY, COMPLETE_IDEMPOTENCY, IdempotencyOutcome
from convertly_core.infra import keys, reads
from convertly_core.infra.functions.conversions import (
    CANCEL,
    CREATE_CONVERSION,
    CreateConversionOutcome,
)
from convertly_core.infra.records import ConversionRecord, ConversionStatus

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def claim_idempotency(
    redis: Redis, owner: str, key: str, body_hash: str, *, ttl_ms: int
) -> tuple[IdempotencyOutcome, str | None]:
    """Claim ``idem:{owner}:{key}``; the outcome says what the caller must do."""
    return await CLAIM_IDEMPOTENCY(redis, owner, key, body_hash, ttl_ms=ttl_ms)


async def complete_idempotency(
    redis: Redis, owner: str, key: str, conv_id: str, *, ttl_ms: int
) -> None:
    """Record the conversion a claimed key produced, so a retry returns it for `ttl_ms`."""
    await COMPLETE_IDEMPOTENCY(redis, owner, key, conv_id, ttl_ms=ttl_ms)


async def release_idempotency(redis: Redis, owner: str, key: str) -> None:
    """Forget a key (its request failed, or it points at an expired conversion)."""
    await redis.delete(keys.idem(owner, key))


async def create_conversion(
    redis: Redis, record: ConversionRecord, *, now: int, limit: int
) -> CreateConversionOutcome:
    """Pin the source file and store `record`.

    Returns:
        `CreateConversionOutcome.CREATED`, `SOURCE_GONE` when the source is gone or expired, or
        `TOO_MANY_ACTIVE` when the owner already has `limit` conversions queued or running
        (then nothing is stored).
    """
    members = sorted(
        str(member) for member in await redis.smembers(keys.convs_active(record.owner))
    )
    return await CREATE_CONVERSION(redis, record, members=members, now=now, limit=limit)


async def active_count(redis: Redis, owner: str) -> int:
    """How many conversions the owner has queued or running.

    A member whose conversion is gone or finished (a lost removal) is not counted; read-only.
    """
    members = [str(m) for m in await redis.smembers(keys.convs_active(owner))]
    if not members:
        return 0
    async with redis.pipeline(transaction=False) as pipe:
        for member in members:
            pipe.hget(keys.conv(member), "status")
        statuses = await pipe.execute()
    live = {ConversionStatus.NOT_STARTED.value, ConversionStatus.IN_PROGRESS.value}
    return sum(1 for status in statuses if status in live)


async def get_conversion(redis: Redis, conv_id: str, *, owner: str) -> ConversionRecord | None:
    """The owner's conversion, or None (also for another session's)."""
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    record = ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    return record if record.owner == owner else None


async def load_conversions(redis: Redis, conv_ids: list[str]) -> list[ConversionRecord | None]:
    """The conversions with these ids, in order; None for one whose hash is gone (core's read)."""
    return await reads.load_conversions(redis, conv_ids)


async def cancel_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> str:
    """Run `CANCEL` on `record`: ``cancelled``, ``requested``, or the finished status it has."""
    return await CANCEL(redis, record, now=now)
