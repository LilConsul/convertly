"""Batches: queue zip unpacks, release held items into free slots, publish summaries, finish.

Every tick, for each batch in ``batches:open``: a zip batch still ``unpacking`` gets its
``convertly.unpack`` task queued on ``queue:fast`` once (``kicked_at`` marks it; a failed send
is retried next tick), or fails once it was queued `queue_timeout_seconds` ago, releasing what it
extracted. For a batch in progress:
release as many held items as the owner has free active slots (`RELEASE_HELD`), then count the
items again when the session's event stream has a new event since the last count (every item
change emits one there) or the last count is `RECOUNT_EVERY_MS` old, publish the counts as a
``batch`` event when they changed (``publish_batch.lua``), and once nothing is left unfinished
set the final status (``finish_batch.lua``). Counts are never kept as counters: a change that
emitted no event (a held item's hash expiring) is counted by the next periodic count, at most a
minute late.
"""

import logging
from typing import TYPE_CHECKING, Final

from redis.exceptions import RedisError
from taskiq.exceptions import SendTaskError
from taskiq.kicker import AsyncKicker

from convertly_core.engine.jobs import UNPACK_TASK, UnpackJob
from convertly_core.errors import BatchErrorCode
from convertly_core.infra import keys
from convertly_core.infra.batches import final_status, summarize_batch
from convertly_core.infra.reads import load_batch, load_conversions
from convertly_core.infra.records import BatchError, BatchRecord, BatchStatus, RecordError
from convertly_core.infra.scripts import (
    EMIT_FN,
    END_BATCH_FN,
    RELEASE_HELD,
    load_lua,
    release_held_args,
    session_ttl_ms,
)
from convertly_core.infra.store import end_unpacking
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis
    from taskiq.abc.broker import AsyncBroker

    from convertly_core.infra.records import BatchSummary, ConversionRecord

logger = logging.getLogger(__name__)

# Counts are recomputed at least this often, even when no event says an item changed: a held
# item whose hash expired, for one, emits nothing.
RECOUNT_EVERY_MS: Final = 60_000

_PUBLISH_BATCH: Final = EMIT_FN + load_lua("convertly_scheduler", "publish_batch.lua")
_FINISH_BATCH: Final = END_BATCH_FN + load_lua("convertly_scheduler", "finish_batch.lua")
_MARK_KICKED: Final = load_lua("convertly_scheduler", "mark_kicked.lua")
UNPACK_TIMED_OUT: Final = BatchError(
    code=BatchErrorCode.TIMEOUT, message="The zip was not unpacked in time."
)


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
    redis: Redis, batch: BatchRecord, summary: BatchSummary, *, seen: str, now: int
) -> bool:
    """Record the count made after event `seen`, and publish `summary` if it changed.

    Publishing stores it and appends a ``batch`` event (``publish_batch.lua``); True when it
    did.
    """
    script_keys = [
        keys.batch(batch.id),
        keys.batch_events(batch.id),
        keys.session_events(batch.owner),
    ]
    argv = [
        summary.model_dump_json(),
        batch.id,
        str(batch.status),
        session_ttl_ms(),
        seen,
        str(now),
    ]
    return bool(await redis.eval(_PUBLISH_BATCH, len(script_keys), *script_keys, *argv))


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
        keys.batches_open_owner(batch.owner),
        keys.batches_owner(batch.owner),
        keys.session_events(batch.owner),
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


async def _time_out_unpack(redis: Redis, batch: BatchRecord, *, now: int) -> bool:
    """Fail a batch still unpacking `queue_timeout_seconds` or more after its task was queued.

    Counted from ``kicked_at`` (from ``created_at`` before the first kick), so a zip that
    waited for the scheduler is not charged for it. The files already taken from the zip are
    released (`end_unpacking`). True when it was that old (failed now, or by a worker or a
    cancel just before).
    """
    since = batch.created_at if batch.kicked_at is None else batch.kicked_at
    if now - since < int(settings.queue_timeout_seconds * 1000):
        return False
    if await end_unpacking(redis, batch, BatchStatus.FAILED, UNPACK_TIMED_OUT, now=now):
        logger.warning(f"Batch {batch.id} was not unpacked in time")
    return True


async def kick_unpack(redis: Redis, broker: AsyncBroker, batch: BatchRecord, *, now: int) -> bool:
    """Queue the unpack task of a zip batch not queued yet, then mark it; True when queued.

    A failed send leaves the batch unmarked, so the next tick tries again. Unpacking is
    idempotent, so a send whose mark was lost (the scheduler died in between) is safe to repeat.
    A message lost after the mark is not queued again (the batch waits for `_time_out_unpack`),
    and taskiq's ``idle_timeout`` reruns an unpack longer than it in parallel: #134.
    """
    if batch.kicked_at is not None:
        return False
    job = UnpackJob(batch_id=batch.id, request_id=batch.request_id)
    try:
        await AsyncKicker(task_name=UNPACK_TASK, broker=broker, labels={}).kiq(
            job.model_dump(mode="json")
        )
    except RedisError, OSError, SendTaskError:
        logger.exception(f"Queueing the unpack of batch {batch.id} failed; retrying next tick")
        return False
    await redis.eval(_MARK_KICKED, 1, keys.batch(batch.id), str(now))
    return True


async def _tick(redis: Redis, broker: AsyncBroker, batch_id: str, *, now: int) -> None:
    batch = await load_batch(redis, batch_id)
    if batch is None:
        await redis.srem(keys.BATCHES_OPEN, batch_id)
        return
    if batch.status is BatchStatus.UNPACKING:  # its items do not exist yet
        if not await _time_out_unpack(redis, batch, now=now):
            await kick_unpack(redis, broker, batch, now=now)
        return
    if batch.status.finished:
        return  # final but not yet off the set
    # The owner's batch index lives while any of its batches is open: another batch's finish
    # may have set a TTL on it, which would drop this one from the list.
    await redis.persist(keys.batches_owner(batch.owner))
    await release(redis, batch, now=now)
    # Read before the items, so an event that lands while they load is counted next tick.
    newest = await newest_event(redis, batch.owner)
    due = batch.counted_at is None or now - batch.counted_at >= RECOUNT_EVERY_MS
    if newest == batch.counted_at_event and not due:
        return  # no item changed since the last count, and it is recent
    ids = [str(item_id) for item_id in await redis.lrange(keys.batch_items(batch_id), 0, -1)]
    items = await load_conversions(redis, ids)
    summary = summarize_batch(batch, items)
    await publish(redis, batch, summary, seen=newest, now=now)  # the final counts before `done`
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


async def tick_batches(redis: Redis, broker: AsyncBroker, *, now: int) -> None:
    """Unpack, release, publish and finish every open batch; one failing never stops the rest.

    `broker` is the ``fast`` queue's, which zip unpacks run on.
    """
    for batch_id in await _oldest_first(redis):
        try:
            await _tick(redis, broker, batch_id, now=now)
        except RedisError, RecordError:
            logger.exception(f"Ticking batch {batch_id} failed")
