"""Live progress over SSE: a snapshot or a replay, then the live entries of one event stream.

Joining a stream never loses an entry. The stream's start id is read first: the client's
`Last-Event-ID` when the stream still holds it (a resume: no snapshot), else the stream's last id
(a fresh start: a snapshot with that id). The endpoint then subscribes to the reader from that id,
and only after that reads the state for the snapshot and catches up with every entry above the id.
An entry written before the subscription is in the catch-up; one written after it reaches the
subscription; one in both is sent once, because the subscription skips every id it has seen.
"""

import json
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from fastapi.sse import ServerSentEvent

from convertly_api.batches import service as batches
from convertly_api.common.pagination import walk_index
from convertly_api.conversions import repository as conversions
from convertly_api.conversions.schemas import ConversionOut
from convertly_api.events import repository
from convertly_api.events.schemas import (
    BatchDoneEventOut,
    BatchEventOut,
    SnapshotOut,
    done_of,
    event_of,
)
from convertly_core.infra import keys

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from pydantic import BaseModel
    from redis.asyncio import Redis

    from convertly_api.events.reader import StreamReader, Subscription
    from convertly_api.events.schemas import StreamEntry
    from convertly_core.infra.records import BatchRecord, ConversionRecord

logger = logging.getLogger(__name__)

# How long a browser waits before it reconnects, sent with the snapshot.
RETRY_MS: Final = 3000
DONE: Final = "done"
# How many of the session's newest conversions its snapshot holds.
SNAPSHOT_LIMIT: Final = 100


@dataclass(frozen=True, slots=True)
class _Joined:
    """A stream joined: its subscription, and what to send before the live entries."""

    subscription: Subscription
    first: list[ServerSentEvent]


def _event(entry: StreamEntry) -> ServerSentEvent | None:
    """The SSE event of a stream entry; None (logged) for an entry that is not a valid event."""
    entry_id, fields = entry
    try:
        event = event_of(fields)
    except KeyError, ValueError, json.JSONDecodeError:
        logger.warning(f"Skipping malformed event stream entry {entry_id}", exc_info=True)
        return None
    # The entry's own name: progress, done, batch or batch_done, as the SSE `event:`.
    return ServerSentEvent(event=fields["event"], id=entry_id, data=event)


def _catch_up(subscription: Subscription, entries: list[StreamEntry]) -> list[ServerSentEvent]:
    """The events of the entries read after subscribing, each marked sent for the live dedupe."""
    events: list[ServerSentEvent] = []
    for entry in entries:
        event = _event(entry)
        subscription.mark_sent(entry[0])
        if event is not None:
            events.append(event)
    return events


async def _join(
    redis: Redis,
    reader: StreamReader,
    key: str,
    last_event_id: str | None,
    snapshot: Callable[[], Awaitable[BaseModel]],
) -> _Joined:
    """Subscribe to `key`, then read the snapshot (unless resuming) and the catch-up."""
    resume = last_event_id is not None and await repository.has_entry(redis, key, last_event_id)
    after = last_event_id if resume and last_event_id else await repository.last_id(redis, key)
    subscription = reader.subscribe(key, after=after)
    try:
        first: list[ServerSentEvent] = []
        if not resume:
            state = await snapshot()
            first.append(ServerSentEvent(event="snapshot", id=after, data=state, retry=RETRY_MS))
        first += _catch_up(subscription, await repository.read_after(redis, key, after))
    except BaseException:
        subscription.close()
        raise
    return _Joined(subscription, first)


async def _live(subscription: Subscription) -> AsyncIterator[ServerSentEvent]:
    async for entry in subscription:
        event = _event(entry)
        if event is not None:
            yield event


async def session_events(
    redis: Redis, reader: StreamReader, owner: str, last_event_id: str | None
) -> AsyncIterator[ServerSentEvent]:
    """Every conversion of the session; ends only when the reader drops the subscription."""

    async def snapshot() -> SnapshotOut:
        window = await walk_index(
            redis,
            keys.convs_owner(owner),
            start=None,
            limit=SNAPSHOT_LIMIT,
            load=partial(conversions.load_conversions, redis),
        )
        return SnapshotOut(items=[ConversionOut.of(record) for record in window.items])

    joined = await _join(redis, reader, keys.session_events(owner), last_event_id, snapshot)
    try:
        for event in joined.first:
            yield event
        async for event in _live(joined.subscription):
            yield event
    finally:
        joined.subscription.close()


async def conversion_events(
    redis: Redis, reader: StreamReader, record: ConversionRecord, last_event_id: str | None
) -> AsyncIterator[ServerSentEvent]:
    """One conversion, up to its ``done``; a finished one gets ``done`` from its record."""
    current = record

    async def snapshot() -> SnapshotOut:
        nonlocal current
        fresh = await conversions.get_conversion(redis, record.id, owner=record.owner)
        current = fresh or record
        return SnapshotOut(items=[ConversionOut.of(current)])

    joined = await _join(redis, reader, keys.conv_events(record.id), last_event_id, snapshot)
    try:
        for event in joined.first:
            yield event
            if event.event == DONE:
                return
        if current.status.finished:  # its `done` is gone from the stream, or the client has it
            yield ServerSentEvent(event=DONE, data=done_of(current))
            return
        async for event in _live(joined.subscription):
            yield event
            if event.event == DONE:
                return
    finally:
        joined.subscription.close()


async def batch_events(
    redis: Redis, reader: StreamReader, record: BatchRecord, last_event_id: str | None
) -> AsyncIterator[ServerSentEvent]:
    """One batch's counts, up to its ``done``; a finished one gets ``done`` from its record."""
    current = record

    async def snapshot() -> BatchEventOut:
        nonlocal current
        fresh = await batches.repository.get_batch(redis, record.id, owner=record.owner)
        current = fresh or record
        return BatchEventOut.of(current, await batches.summary_of(redis, current))

    joined = await _join(redis, reader, keys.batch_events(record.id), last_event_id, snapshot)
    try:
        for event in joined.first:
            yield event
            if event.event == DONE:
                return
        if current.status.finished:  # its `done` is gone from the stream, or the client has it
            done = BatchDoneEventOut(batch_id=current.id, status=current.status)
            yield ServerSentEvent(event=DONE, data=done)
            return
        async for event in _live(joined.subscription):
            yield event
            if event.event == DONE:
                return
    finally:
        joined.subscription.close()
