"""Conversion records in Redis: ``conv:{id}``, its owner index and the source file's pins.

Key names come from `convertly_core.infra.keys` and the hash encoding from
`convertly_core.infra.records`, shared with the worker. Creating a conversion pins its source
file and queues it on its session's pending list in the same Lua script, so Redis applies it
all at once.
"""

from typing import TYPE_CHECKING, Final, Literal, cast

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord
from convertly_core.infra.scripts import (
    CANCEL,
    EMIT_FN,
    JOIN_ROTATION_FN,
    cancel_args,
    flatten,
    session_ttl_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
# at the back of the owner's pending list (the owner joins the round-robin list once):
# 1 created, 0 when the file is gone, expired or another session's. The owner's index keeps
# living until the newest conversion expires (GT never sets a TTL on a key without one, so the
# first conversion sets it plainly) and drops entries older than the file lifetime.
# Emits a ``progress`` / ``queued`` event.
# KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner, pending:{queue}:{owner},
#       pending:{queue}:sessions, conv:{id}:events, session:{owner}:events
# ARGV: owner, now, conversion id, created_at, expires_at, cutoff (now - file lifetime),
#       session event stream TTL in ms, then the conversion hash's field/value pairs.
_CREATE_CONVERSION: Final = (
    JOIN_ROTATION_FN
    + EMIT_FN
    + """
local f = redis.call('HMGET', KEYS[1], 'owner', 'expires_at')
if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then return 0 end
redis.call('SADD', KEYS[2], ARGV[3])
redis.call('HSET', KEYS[3], unpack(ARGV, 8))
redis.call('ZADD', KEYS[4], ARGV[4], ARGV[3])
if redis.call('PTTL', KEYS[4]) < 0 then
  redis.call('PEXPIREAT', KEYS[4], ARGV[5])
else
  redis.call('PEXPIREAT', KEYS[4], ARGV[5], 'GT')
end
redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', '(' .. ARGV[6])
redis.call('RPUSH', KEYS[5], ARGV[3])
join_rotation(KEYS[6], ARGV[1])
emit(KEYS[3], KEYS[7], KEYS[8], ARGV[7],
     {'event', 'progress', 'conversion_id', ARGV[3], 'stage', 'queued'})
return 1
"""
)


# Claim an idempotency key: absent -> start it as ``processing`` with a short TTL, so a request
# killed before it completes blocks retries only briefly.
# Returns {outcome, conv_id}: ``new``, ``reused`` (same key, another body), ``in_progress`` or
# ``done`` (with the conversion id).
# KEYS: idem:{owner}:{key}   ARGV: body hash, ttl in ms
_CLAIM_IDEMPOTENCY: Final = """
local f = redis.call('HMGET', KEYS[1], 'body_hash', 'state', 'conv_id')
if not f[2] then
  redis.call('HSET', KEYS[1], 'state', 'processing', 'body_hash', ARGV[1])
  redis.call('PEXPIRE', KEYS[1], ARGV[2])
  return {'new', ''}
end
if f[1] ~= ARGV[1] then return {'reused', ''} end
if f[2] == 'processing' then return {'in_progress', ''} end
return {'done', f[3] or ''}
"""

# Mark a claimed key ``done`` with its conversion and give it its full TTL; a key that already
# expired stays gone. KEYS: idem:{owner}:{key}   ARGV: conversion id, ttl in ms
_COMPLETE_IDEMPOTENCY: Final = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
redis.call('HSET', KEYS[1], 'state', 'done', 'conv_id', ARGV[1])
redis.call('PEXPIRE', KEYS[1], ARGV[2])
return 1
"""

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


async def create_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> bool:
    """Pin the source file and store `record`; False when the source is gone or expired."""
    created = await redis.eval(
        _CREATE_CONVERSION,
        8,
        keys.file(record.source_file),
        keys.file_pins(record.source_file),
        keys.conv(record.id),
        keys.convs_owner(record.owner),
        keys.pending(record.queue, record.owner),
        keys.pending_sessions(record.queue),
        keys.conv_events(record.id),
        keys.session_events(record.owner),
        record.owner,
        str(now),
        record.id,
        str(record.created_at),
        str(record.expires_at),
        str(now - settings.file_ttl_seconds * 1000),
        session_ttl_ms(),
        *flatten(record.to_hash()),
    )
    return bool(created)


async def get_conversion(redis: Redis, conv_id: str, *, owner: str) -> ConversionRecord | None:
    """The owner's conversion, or None (also for another session's)."""
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    record = ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    return record if record.owner == owner else None


async def list_conversions(redis: Redis, *, owner: str, limit: int) -> list[ConversionRecord]:
    """The owner's newest conversions first, at most `limit`."""
    ids = [str(i) for i in await redis.zrevrange(keys.convs_owner(owner), 0, limit - 1)]
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    return [
        ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in row.items()})
        for conv_id, row in zip(ids, rows, strict=True)
        if row
    ]


async def cancel_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> str:
    """Run `CANCEL` on `record`: ``cancelled``, ``requested``, or the finished status it has."""
    script_keys, argv = cancel_args(record, now=now)
    return str(await redis.eval(CANCEL, len(script_keys), *script_keys, *argv))
