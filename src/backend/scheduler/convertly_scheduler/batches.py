"""Batches: release held items into free slots, publish summaries, set the final status.

Every tick, for each batch in ``batches:open``: release as many held items as the owner has free
active slots (`RELEASE_HELD`), then, when the session's event stream has a new event since the
items were last counted (every item change emits one there), count them again, publish the
counts as a ``batch`` event when they changed, and once nothing is left unfinished set the final
status (``finish_batch.lua``). Counts are never kept as counters, so a missed event never leaves
them wrong: the next count computes them again.
"""

import logging
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError

from convertly_core.infra import keys
from convertly_core.infra.batches import final_status, summarize_batch
from convertly_core.infra.reads import load_conversions
from convertly_core.infra.records import BatchRecord, BatchStatus, RecordError
from convertly_core.infra.scripts import (
    EMIT_FN,
    EVENTS_MAXLEN,
    KEEP_LISTED_FN,
    RELEASE_HELD,
    load_lua,
    release_held_args,
    session_ttl_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis
    from redis.typing import EncodableT, FieldT

    from convertly_core.infra.records import BatchSummary, ConversionRecord

logger = logging.getLogger(__name__)

_FINISH_BATCH: Final = (
    EMIT_FN + KEEP_LISTED_FN + load_lua("convertly_scheduler", "finish_batch.lua")
)


async def load_batch(redis: Redis, batch_id: str) -> BatchRecord | None:
    """The batch `batch_id`; None when its hash is gone or malformed (logged)."""
    fields = await redis.hgetall(keys.batch(batch_id))
    if not fields:
        return None
    try:
        return BatchRecord.from_hash(
            batch_id, {str(field): str(value) for field, value in fields.items()}
        )
    except RecordError:
        logger.exception(f"Batch {batch_id} has a malformed record")
        return None


async def release(redis: Redis, batch: BatchRecord, *, now: int) -> int:
    """Release held items of `batch` into the owner's free active slots; the number released."""
    limit = settings.max_active_conversions
    head = [str(conv_id) for conv_id in await redis.lrange(keys.batch_held(batch.id), 0, limit - 1)]
    if not head:
        return 0
    members = sorted(str(member) for member in await redis.smembers(keys.convs_active(batch.owner)))
    records = {
        record.id: record for record in await load_conversions(redis, head) if record is not None
    }
    script_keys, argv = release_held_args(
        batch.owner, batch.id, head, records, members, limit=limit, now=now
    )
    return int(await redis.eval(RELEASE_HELD, len(script_keys), *script_keys, *argv))


async def newest_event(redis: Redis, owner: str) -> str:
    """The id of the newest event on the owner's session stream; "" when it has none."""
    newest = await redis.xrevrange(keys.session_events(owner), count=1)
    return str(newest[0][0]) if newest is not None and len(newest) > 0 else ""


async def publish(
    redis: Redis, batch: BatchRecord, summary: BatchSummary, *, counted_at_event: str
) -> bool:
    """Record the count at `counted_at_event`, and publish `summary` if it changed.

    Publishing stores it and appends a ``batch`` event; True when it did.
    """
    changed = summary != batch.summary
    encoded = summary.model_dump_json()
    fields: dict[FieldT, EncodableT] = {
        "event": "batch",
        "batch_id": batch.id,
        "status": str(batch.status),
        "summary": encoded,
    }
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(keys.batch(batch.id), "counted_at_event", counted_at_event)
        if changed:
            pipe.hset(keys.batch(batch.id), "summary", encoded)
            pipe.xadd(keys.batch_events(batch.id), fields, maxlen=EVENTS_MAXLEN, approximate=True)
            pipe.xadd(
                keys.session_events(batch.owner), fields, maxlen=EVENTS_MAXLEN, approximate=True
            )
            pipe.pexpire(keys.session_events(batch.owner), int(session_ttl_ms()))
        await pipe.execute()
    return changed


async def finish(  # noqa: PLR0913 - keyword-only: the final state
    redis: Redis,
    batch: BatchRecord,
    status: BatchStatus,
    summary: BatchSummary,
    *,
    now: int,
    expires_at: int,
) -> bool:
    """Set the batch's final `status`; False when it was already final."""
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.batch_events(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(batch.owner),
        keys.session_events(batch.owner),
        keys.batches_open_owner(batch.owner),
    ]
    argv = [
        batch.id,
        status,
        str(now),
        str(expires_at),
        session_ttl_ms(),
        summary.model_dump_json(),
    ]
    return bool(await redis.eval(_FINISH_BATCH, len(script_keys), *script_keys, *argv))


def _expires_at(items: list[ConversionRecord | None], *, now: int) -> int:
    """When a finished batch expires: with its latest item, else a file TTL from `now`."""
    latest = max((item.expires_at for item in items if item is not None), default=None)
    return latest if latest is not None else now + settings.file_ttl_seconds * 1000


async def _tick(redis: Redis, batch_id: str, *, now: int) -> None:
    batch = await load_batch(redis, batch_id)
    if batch is None:
        await redis.srem(keys.BATCHES_OPEN, batch_id)
        return
    if batch.status.finished:
        return  # final but not yet off the set
    # The owner's batch index lives while any of its batches is open: another batch's finish
    # may have set a TTL on it, which would drop this one from the list.
    await redis.persist(keys.batches_owner(batch.owner))
    await release(redis, batch, now=now)
    # Read before the items, so an event that lands while they load is counted next tick.
    newest = await newest_event(redis, batch.owner)
    if newest == batch.counted_at_event:
        return  # no item changed since the last count
    ids = [str(item_id) for item_id in await redis.lrange(keys.batch_items(batch_id), 0, -1)]
    items = await load_conversions(redis, ids)
    summary = summarize_batch(batch, items)
    await publish(redis, batch, summary, counted_at_event=newest)  # the final counts before `done`
    status = final_status(summary)
    if status is None:
        return
    expires_at = _expires_at(items, now=now)
    if await finish(redis, batch, status, summary, now=now, expires_at=expires_at):
        logger.info(f"Batch {batch_id} finished {status}")


async def _oldest_first(redis: Redis) -> list[str]:
    """The open batches, oldest first, so freed slots go to a session's earlier batch first."""
    ids = sorted(str(batch_id) for batch_id in await redis.smembers(keys.BATCHES_OPEN))
    async with redis.pipeline(transaction=False) as pipe:
        for batch_id in ids:
            pipe.hget(keys.batch(batch_id), "created_at")
        created = await pipe.execute()
    order = {
        batch_id: int(at) if str(at or "").isdigit() else 0
        for batch_id, at in zip(ids, created, strict=True)
    }
    return sorted(ids, key=lambda batch_id: (order[batch_id], batch_id))


async def tick_batches(redis: Redis, *, now: int) -> None:
    """Release, publish and finish every open batch; one failing batch never stops the rest."""
    for batch_id in await _oldest_first(redis):
        try:
            await _tick(redis, batch_id, now=now)
        except RedisError, RecordError:
            logger.exception(f"Ticking batch {batch_id} failed")
