"""Conversion records in Redis: ``conv:{id}``, its owner index and the source file's pins.

Key names come from `convertly_core.infra.keys` and the hash encoding from
`convertly_core.infra.records`, shared with the worker. Creating a conversion pins its source
file and queues it on its session's pending list in the same Lua script, so Redis applies it
all at once.
"""

from enum import IntEnum
from typing import TYPE_CHECKING, Final, Literal, cast

from convertly_core.infra import keys
from convertly_core.infra.job_secrets import JOB_SECRET_TTL_SECONDS
from convertly_core.infra.records import ConversionRecord, ConversionStatus
from convertly_core.infra.scripts import (
    CANCEL,
    EMIT_FN,
    JOIN_ROTATION_FN,
    cancel_args,
    flatten,
    load_lua,
    session_ttl_ms,
)

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Pin the file, create the conversion and queue it; returns a `CreateOutcome` code.
_CREATE_CONVERSION: Final = (
    JOIN_ROTATION_FN + EMIT_FN + load_lua("convertly_api.conversions", "create_conversion.lua")
)


# Claim an idempotency key: {outcome, conv_id}.
_CLAIM_IDEMPOTENCY: Final = load_lua("convertly_api.conversions", "claim_idempotency.lua")

# Mark a claimed idempotency key done with its conversion.
_COMPLETE_IDEMPOTENCY: Final = load_lua("convertly_api.conversions", "complete_idempotency.lua")

type IdempotencyOutcome = Literal["new", "reused", "in_progress", "done"]


async def claim_idempotency(
    redis: Redis, owner: str, key: str, body_hash: str, *, ttl_ms: int
) -> tuple[IdempotencyOutcome, str | None]:
    """Claim ``idem:{owner}:{key}``; the outcome says what the caller must do."""
    outcome, conv_id = await redis.eval(
        _CLAIM_IDEMPOTENCY, 1, keys.idem(owner, key), body_hash, str(ttl_ms)
    )
    return cast("IdempotencyOutcome", str(outcome)), (str(conv_id) or None)


async def complete_idempotency(
    redis: Redis, owner: str, key: str, conv_id: str, *, ttl_ms: int
) -> None:
    """Record the conversion a claimed key produced, so a retry returns it for `ttl_ms`."""
    await redis.eval(_COMPLETE_IDEMPOTENCY, 1, keys.idem(owner, key), conv_id, str(ttl_ms))


async def release_idempotency(redis: Redis, owner: str, key: str) -> None:
    """Forget a key (its request failed, or it points at an expired conversion)."""
    await redis.delete(keys.idem(owner, key))


async def get_reuse(redis: Redis, owner: str, reuse_key: str) -> str | None:
    """The id of the conversion that last produced this result for `owner`, if any."""
    conv_id = await redis.get(keys.reuse(owner, reuse_key))
    return None if conv_id is None else str(conv_id)


class CreateOutcome(IntEnum):
    """What `create_conversion` did; the values are the codes ``create_conversion.lua`` returns."""

    CREATED = 1
    SOURCE_GONE = 0
    TOO_MANY_ACTIVE = -2


async def create_conversion(
    redis: Redis,
    record: ConversionRecord,
    *,
    now: int,
    limit: int,
    sealed_secrets: str | None = None,
) -> CreateOutcome:
    """Pin the source file and store `record`.

    Returns:
        `CreateOutcome.CREATED`, `SOURCE_GONE` when the source is gone or expired, or
        `TOO_MANY_ACTIVE` when the owner already has `limit` conversions queued or running
        (then nothing is stored).
    """
    members = sorted(await redis.smembers(keys.convs_active(record.owner)))
    fixed_keys = (
        keys.file(record.source_file),
        keys.file_pins(record.source_file),
        keys.conv(record.id),
        keys.convs_owner(record.owner),
        keys.pending(record.queue, record.owner),
        keys.pending_sessions(record.queue),
        keys.conv_events(record.id),
        keys.session_events(record.owner),
        keys.convs_active(record.owner),
        keys.secret(record.id),
    )
    outcome = await redis.eval(
        _CREATE_CONVERSION,
        len(fixed_keys) + len(members),
        *fixed_keys,
        *(keys.conv(str(member)) for member in members),
        record.owner,
        str(now),
        record.id,
        str(record.created_at),
        str(record.expires_at),
        session_ttl_ms(),
        str(limit),
        str(len(members)),
        sealed_secrets or "",
        str(JOB_SECRET_TTL_SECONDS),
        *(str(member) for member in members),
        *flatten(record.to_hash()),
    )
    return CreateOutcome(int(outcome))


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
    """The conversions with these ids, in order; None for one whose hash is gone."""
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in conv_ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    return [
        ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in row.items()})
        if row
        else None
        for conv_id, row in zip(conv_ids, rows, strict=True)
    ]


async def cancel_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> str:
    """Run `CANCEL` on `record`: ``cancelled``, ``requested``, or the finished status it has."""
    script_keys, argv = cancel_args(record, now=now)
    return str(await redis.eval(CANCEL, len(script_keys), *script_keys, *argv))
