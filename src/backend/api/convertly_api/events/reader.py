"""One Redis stream reader per API process, shared by every open event stream.

The reader follows each stream key that has a subscriber with one `XREAD BLOCK` over all of them, on its own
client (one connection, whatever the number of subscribers), and puts each entry on the bounded queue of every
subscriber of that key.

Joining: the endpoint calls `subscribe(key, after=<last id it has>)` **first**, then catches up with
`XRANGE <key> (<after> +`, calling `Subscription.mark_sent` for each entry it sends, then iterates the
subscription. A subscription skips every entry whose id is not above the last one sent, so an entry that is
both in the catch-up and on the queue is sent once.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Self, cast

from redis.exceptions import RedisError

from convertly_core.infra.functions.events import EVENTS_MAXLEN

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_api.events.schemas import StreamEntry

logger = logging.getLogger(__name__)

type EntryId = tuple[int, int]
# What `XREAD` returns on a client with `decode_responses=True` (RESP2): per key, its new entries.
type XReadReply = list[tuple[str, list[StreamEntry]]]

BACKOFF_START_SECONDS = 0.5
BACKOFF_MAX_SECONDS = 10.0
# Room for one trimmed stream's whole history plus live headroom: a client joining below that history
# is replayed all of it by the first XREAD (before its catch-up marks anything sent) and must not overflow.
DEFAULT_QUEUE_SIZE = 2 * EVENTS_MAXLEN


def parse_id(entry_id: str) -> EntryId:
    """A stream entry id (``<ms>-<seq>``) as an ordered pair; `ValueError` if malformed."""
    ms, sep, seq = entry_id.partition("-")
    if not sep or not ms.isdigit() or not seq.isdigit():
        raise ValueError(f"not a stream entry id: {entry_id!r}")
    return int(ms), int(seq)


class Subscription:
    """The entries of one stream for one client: an async iterator of `StreamEntry`.

    Iteration ends when the subscription is closed, dropped by the reader for falling behind, or the reader
    stops.
    """

    def __init__(self, reader: StreamReader, key: str, after: str, queue_size: int) -> None:
        self.key = key
        self._last = parse_id(after)
        self._last_id = after
        self._reader = reader
        self._queue: asyncio.Queue[StreamEntry] = asyncio.Queue(queue_size)
        self._closed = False

    @property
    def last_id(self) -> str:
        """The id of the last entry sent to the client (the `after` it subscribed with, at first)."""
        return self._last_id

    def mark_sent(self, entry_id: str) -> None:
        """Record that the client got `entry_id` some other way (the catch-up); older ids are ignored."""
        parsed = parse_id(entry_id)
        if parsed > self._last:
            self._last, self._last_id = parsed, entry_id

    def is_new(self, entry_id: str) -> bool:
        return parse_id(entry_id) > self._last

    def close(self) -> None:
        """Stop following the stream and end the iteration. Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        self._reader.unsubscribe(self)
        self._queue.shutdown(immediate=True)

    def offer(self, entry: StreamEntry) -> bool:
        """Queue `entry` unless already sent; False when the queue is full."""
        if not self.is_new(entry[0]):
            return True
        try:
            self._queue.put_nowait(entry)
        except asyncio.QueueFull:
            return False
        return True

    def end(self) -> None:
        """The reader stops: deliver what is queued, then end the iteration."""
        self._closed = True
        self._queue.shutdown()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> StreamEntry:
        while True:
            try:
                entry = await self._queue.get()
            except asyncio.QueueShutDown:
                raise StopAsyncIteration from None
            if self.is_new(entry[0]):
                self.mark_sent(entry[0])
                return entry


class StreamReader:
    """Follows the stream keys that have subscribers and fans their entries out."""

    def __init__(
        self, redis: Redis, *, block_ms: int = 1000, queue_size: int = DEFAULT_QUEUE_SIZE
    ) -> None:
        self._redis = redis
        self._block_ms = block_ms
        self._queue_size = queue_size
        self._cursors: dict[str, str] = {}
        self._subscribers: dict[str, set[Subscription]] = {}
        self._wakeup = asyncio.Event()

    @property
    def followed(self) -> set[str]:
        """The stream keys being read."""
        return set(self._cursors)

    def subscribe(self, key: str, after: str) -> Subscription:
        """Follow `key` for a new subscriber whose client has every entry up to `after`.

        A key not followed yet starts reading after `after`; a followed one keeps its cursor.
        """
        subscription = Subscription(self, key, after, self._queue_size)
        self._cursors.setdefault(key, after)
        self._subscribers.setdefault(key, set()).add(subscription)
        self._wakeup.set()
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        """Forget `subscription`; drop its key when no subscriber is left."""
        subscribers = self._subscribers.get(subscription.key)
        if subscribers is None:
            return
        subscribers.discard(subscription)
        if not subscribers:
            del self._subscribers[subscription.key]
            del self._cursors[subscription.key]

    async def run(self) -> None:
        """Read until cancelled; on Redis errors, back off and retry with the cursors kept."""
        delay = BACKOFF_START_SECONDS
        try:
            while True:
                try:
                    await self._read_once()
                except RedisError, OSError:
                    logger.warning(
                        f"Stream reader: Redis failed, retrying in {delay:g} s", exc_info=True
                    )
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, BACKOFF_MAX_SECONDS)
                except Exception:  # process boundary: a crash would silence every stream
                    logger.exception(f"Stream reader: unexpected error, retrying in {delay:g} s")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, BACKOFF_MAX_SECONDS)
                else:
                    delay = BACKOFF_START_SECONDS
        finally:
            self._end_all()

    async def _read_once(self) -> None:
        self._wakeup.clear()
        if not self._cursors:
            try:
                async with asyncio.timeout(self._block_ms / 1000):
                    await self._wakeup.wait()
            except TimeoutError:
                pass
            return
        reply = await self._redis.xread(streams=dict(self._cursors), block=self._block_ms)
        for key, entries in cast("XReadReply", reply or []):
            for entry in entries:
                self._deliver(key, entry)

    def _deliver(self, key: str, entry: StreamEntry) -> None:
        cursor = self._cursors.get(key)
        if cursor is None:  # unfollowed while XREAD was waiting
            return
        if parse_id(entry[0]) > parse_id(cursor):
            self._cursors[key] = entry[0]
        for subscription in list(self._subscribers[key]):
            if not subscription.offer(entry):
                logger.info(f"Stream reader: a subscriber of {key} fell behind; closing it")
                subscription.close()

    def _end_all(self) -> None:
        subscriptions = [sub for subs in self._subscribers.values() for sub in subs]
        self._subscribers.clear()
        self._cursors.clear()
        for subscription in subscriptions:
            subscription.end()
