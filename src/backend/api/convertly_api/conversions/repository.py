"""Conversion records in Redis: ``conv:{id}``, its owner index and the source file's pins.

Key names come from `convertly_core.infra.keys` and the hash encoding from
`convertly_core.infra.records`, shared with the worker. Creating a conversion pins its source
file and queues it on its session's pending list in the same Lua script, so Redis applies it
all at once.
"""

from typing import TYPE_CHECKING, Final, Literal, cast

from convertly_api.conversions.schemas import PageCursor
from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord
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

    from convertly_core.infra.records import ConversionStatus

# How many index entries the list walk reads at a time.
PAGE_CHUNK: Final = 100

# Pin the file, create the conversion and queue it; 1 created, 0 file gone.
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


def _matches(
    record: ConversionRecord, statuses: frozenset[ConversionStatus], targets: frozenset[str]
) -> bool:
    """Whether `record` passes the filters; an empty filter passes everything."""
    return (not statuses or record.status in statuses) and (not targets or record.target in targets)


async def _hashes(redis: Redis, conv_ids: list[str]) -> list[dict[str, str]]:
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in conv_ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    return [{str(k): str(v) for k, v in row.items()} for row in rows]


async def list_page(  # noqa: PLR0913 - keyword-only: the owner, the page and its filters
    redis: Redis,
    *,
    owner: str,
    after: PageCursor | None,
    limit: int,
    statuses: frozenset[ConversionStatus],
    targets: frozenset[str],
) -> tuple[list[ConversionRecord], PageCursor | None]:
    """One page of the owner's conversions, newest first (``created_at``, then id, descending).

    Walks ``convs:owner:{owner}`` from `after` in chunks of `PAGE_CHUNK`, keeping those that
    match the filters until one more than `limit` is found or the index ends; ids whose hash
    is gone are skipped and dropped from the index. Returns the page and, when another
    follows, the cursor after its last item.
    """
    index = keys.convs_owner(owner)
    top: int | str = "+inf" if after is None else after.created_at
    found: list[ConversionRecord] = []
    gone: list[str] = []
    offset = 0
    while len(found) <= limit:
        chunk = await redis.zrevrangebyscore(
            index, top, "-inf", start=offset, num=PAGE_CHUNK, withscores=True
        )
        if not chunk:
            break
        offset += len(chunk)
        members = [
            str(member)
            for member, score in chunk
            if after is None or (int(score), str(member)) < (after.created_at, after.id)
        ]
        for conv_id, row in zip(members, await _hashes(redis, members), strict=True):
            if not row:
                gone.append(conv_id)
                continue
            record = ConversionRecord.from_hash(conv_id, row)
            if _matches(record, statuses, targets):
                found.append(record)
    if gone:  # after the walk, so the offsets it used stay right
        await redis.zrem(index, *gone)
    if len(found) <= limit:
        return found, None
    page = found[:limit]
    return page, PageCursor(created_at=page[-1].created_at, id=page[-1].id)


async def cancel_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> str:
    """Run `CANCEL` on `record`: ``cancelled``, ``requested``, or the finished status it has."""
    script_keys, argv = cancel_args(record, now=now)
    return str(await redis.eval(CANCEL, len(script_keys), *script_keys, *argv))
