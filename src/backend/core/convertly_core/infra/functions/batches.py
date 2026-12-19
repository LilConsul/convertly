"""The functions that store, release, count and end batches (``lua/batches/``), and their arguments.

The API stores a file batch with its held items (`CREATE_BATCH`) or a zip batch ``unpacking``
(`STORE_UNPACKING`), whose items the unpacking worker then creates (`CREATE_UNPACKED`); both item
creations share the ``add_items`` helper. Held items move into their queue as the owner's active
slots free up (`RELEASE_HELD`, every scheduler tick; also right after a create). The scheduler
publishes a batch's counts (`PUBLISH_BATCH`) and sets its final status (`FINISH_BATCH`); a zip
batch that cannot finish unpacking ends with `END_UNPACK`, and the API cancels a batch's items
at once with `CANCEL_BATCH`.

Pure strings and lists: no Redis import.
"""

import json
from enum import IntEnum
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.common import (
    Key,
    finished_expiry,
    pack,
    session_ttl_ms,
)
from convertly_core.infra.functions.conversions import conv_keys
from convertly_core.infra.metrics import MetricName
from convertly_core.infra.records import BatchStatus

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from convertly_core.infra.functions.loader import Args
    from convertly_core.infra.records import (
        BatchError,
        BatchRecord,
        BatchSummary,
        ConversionRecord,
    )


class CreateBatchOutcome(IntEnum):
    """What `CREATE_BATCH`, `STORE_UNPACKING` or `CREATE_UNPACKED` did: the codes they return."""

    TOO_MANY_OPEN = -2
    SOURCE_GONE = 0
    CREATED = 1
    NOT_UNPACKING = 2


def release_held_args(  # noqa: PLR0913 - keyword-only: the limit and the clock
    owner: str,
    batch_id: str,
    head: Sequence[str],
    records: Mapping[str, ConversionRecord],
    active_members: Sequence[str],
    *,
    limit: int,
    now: int,
) -> Args:
    """``(KEYS, ARGV)`` for `RELEASE_HELD`.

    `head` is the head of ``batch:{id}:held`` as read (up to `limit` ids), `records` the
    conversions of those ids that still exist, `active_members` the ids in
    ``convs:active:{owner}``. A gone id is passed too, so the function pops it; its queue keys
    are never written, so any queue's will do.
    """
    nodes = _release_nodes(owner, head, records, active_members)
    return pack({"release": _release_layout(owner, batch_id, nodes, limit=limit, now=now)})


def _items_layout(
    batch: BatchRecord, items: Sequence[ConversionRecord], order: Sequence[str], now: int
) -> dict[str, object]:
    """What `add_items` reads: one node per source and conversion, with both keys and data.

    `order` is every item id in submit order, reused conversions included.
    """
    sources = list(dict.fromkeys(item.source_file for item in items))
    source_index = {source: position for position, source in enumerate(sources, start=1)}
    source_nodes: list[dict[str, object]] = [
        {"file": Key(keys.file(source)), "pins": Key(keys.file_pins(source))} for source in sources
    ]
    conversion_nodes: list[dict[str, object]] = [
        {
            "id": item.id,
            "hash": item.to_hash(),
            "source": source_index[item.source_file],
            "key": Key(keys.conv(item.id)),
            "events": Key(keys.conv_events(item.id)),
        }
        for item in items
    ]
    return {
        "owner": batch.owner,
        "ttl": session_ttl_ms(),
        "expires_at": _latest_expiry(items, now),
        "list": Key(keys.batch_items(batch.id)),
        "held": Key(keys.batch_held(batch.id)),
        "index": Key(keys.convs_owner(batch.owner)),
        "session_events": Key(keys.session_events(batch.owner)),
        "order": list(order),
        "sources": source_nodes,
        "conversions": conversion_nodes,
    }


def _release_nodes(
    owner: str,
    head: Sequence[str],
    records: Mapping[str, ConversionRecord],
    active_members: Sequence[str],
) -> dict[str, object]:
    """The members and release candidates `release_held` reads: each id next to its keys."""
    candidates: list[dict[str, object]] = []
    for conv_id in head:
        conv = records.get(conv_id)
        queue = "fast" if conv is None else conv.queue
        candidates.append(
            {
                "id": conv_id,
                "conv": Key(keys.conv(conv_id)),
                "events": Key(keys.conv_events(conv_id)),
                "pending": Key(keys.pending(queue, owner)),
                "sessions": Key(keys.pending_sessions(queue)),
            }
        )
    return {
        "members": [{"id": member, "key": Key(keys.conv(member))} for member in active_members],
        "candidates": candidates,
    }


def _release_layout(
    owner: str, batch_id: str, nodes: dict[str, object], *, limit: int, now: int
) -> dict[str, object]:
    """What `release_held` reads: the owner's slots and batch keys, and the `nodes`."""
    return {
        "owner": owner,
        "limit": str(limit),
        "ttl": session_ttl_ms(),
        "now": str(now),
        "active": Key(keys.convs_active(owner)),
        "list": Key(keys.batch_held(batch_id)),
        "session_events": Key(keys.session_events(owner)),
        "batch": Key(keys.batch(batch_id)),
        **nodes,
    }


def _release_after_create(
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    active_members: Sequence[str],
    *,
    active_limit: int,
    now: int,
) -> dict[str, object]:
    """The `release` subtree of a create: the first `active_limit` new items are candidates."""
    head = [item.id for item in items[:active_limit]]
    nodes = _release_nodes(batch.owner, head, {item.id: item for item in items}, active_members)
    return _release_layout(batch.owner, batch.id, nodes, limit=active_limit, now=now)


def _open_layout(
    batch: BatchRecord, open_batches: Sequence[str], open_limit: int
) -> dict[str, object]:
    """What `open_batch` reads: the owner's open-batch keys, limit and listed open batches."""
    return {
        "all": Key(keys.BATCHES_OPEN),
        "owner": Key(keys.batches_open_owner(batch.owner)),
        "index": Key(keys.batches_owner(batch.owner)),
        "ttl": session_ttl_ms(),
        "limit": str(open_limit),
        "listed": [{"id": open_id, "key": Key(keys.batch(open_id))} for open_id in open_batches],
    }


def _latest_expiry(items: Sequence[ConversionRecord], now: int) -> str:
    return str(max((item.expires_at for item in items), default=now))


def create_batch_args(  # noqa: PLR0913 - keyword-only: what the caller read and the limits
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    active_members: Sequence[str],
    open_batches: Sequence[str],
    now: int,
    active_limit: int,
    open_limit: int,
) -> Args:
    """``(KEYS, ARGV)`` for `CREATE_BATCH`: store the file batch `batch` and its new `items`.

    Args:
        batch: The batch to store.
        items: The new conversions, with ``batch`` set (stage ``held``).
        order: Every item id in submit order, reused conversions included.
        active_members: The ids in ``convs:active:{owner}``, as the caller read them.
        open_batches: The ids in ``batches:open:{owner}``, as the caller read them.
        now: Epoch milliseconds.
        active_limit: The active-conversions limit; the first `active_limit` items are release
            candidates.
        open_limit: The open-batches limit.
    """
    return pack(
        {
            "metrics": Key(keys.metrics(MetricName.BATCHES)),
            "now": str(now),
            "batch": {"id": batch.id, "hash": batch.to_hash()},
            "batch_key": Key(keys.batch(batch.id)),
            "open": _open_layout(batch, open_batches, open_limit),
            "items": _items_layout(batch, items, order, now),
            "release": _release_after_create(
                batch, items, active_members, active_limit=active_limit, now=now
            ),
        }
    )


def store_unpacking_args(
    batch: BatchRecord, *, open_batches: Sequence[str], now: int, open_limit: int
) -> Args:
    """``(KEYS, ARGV)`` for `STORE_UNPACKING`: store the zip batch `batch` ``unpacking``.

    `open_batches` are the ids in ``batches:open:{owner}``, as the caller read them.

    Raises:
        ValueError: `batch` has no zip.
    """
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip to unpack")
    return pack(
        {
            "owner": batch.owner,
            "now": str(now),
            "batch": {"id": batch.id, "hash": batch.to_hash()},
            "batch_key": Key(keys.batch(batch.id)),
            "open": _open_layout(batch, open_batches, open_limit),
            "zip": Key(keys.file(batch.source_archive)),
            "zip_unpacking": Key(keys.file_unpacking(batch.source_archive)),
            "metrics": Key(keys.metrics(MetricName.BATCHES)),
        }
    )


def create_unpacked_args(  # noqa: PLR0913 - keyword-only: what the caller read and the limit
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    active_members: Sequence[str],
    now: int,
    active_limit: int,
) -> Args:
    """``(KEYS, ARGV)`` for `CREATE_UNPACKED`: store the unpacked zip batch `batch`, its `items`.

    Arguments as `create_batch_args`; the batch counts among the open batches already.

    Raises:
        ValueError: `batch` has no zip.
    """
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip it was unpacked from")
    return pack(
        {
            "now": str(now),
            "batch": {"id": batch.id, "hash": batch.to_hash()},
            "batch_key": Key(keys.batch(batch.id)),
            "zip_unpacking": Key(keys.file_unpacking(batch.source_archive)),
            "items": _items_layout(batch, items, order, now),
            "release": _release_after_create(
                batch, items, active_members, active_limit=active_limit, now=now
            ),
        }
    )


def _end_node(batch: BatchRecord) -> dict[str, object]:
    """What `end_batch` reads: the batch's id and the keys every batch end touches."""
    return {
        "id": batch.id,
        "key": Key(keys.batch(batch.id)),
        "events": Key(keys.batch_events(batch.id)),
        "open": Key(keys.BATCHES_OPEN),
        "open_owner": Key(keys.batches_open_owner(batch.owner)),
        "index": Key(keys.batches_owner(batch.owner)),
        "session_events": Key(keys.session_events(batch.owner)),
        "metrics": Key(keys.metrics(MetricName.BATCHES)),
    }


def end_unpack_args(
    batch: BatchRecord, status: BatchStatus, error: BatchError | None, *, now: int
) -> Args:
    """``(KEYS, ARGV)`` for `END_UNPACK`: end `batch` as `status` at `now`, with `error` if any.

    The batch expires `finished_expiry` of `now`.

    Raises:
        ValueError: `status` is not ``failed`` or ``cancelled``, or `batch` has no zip.
    """
    if status not in {BatchStatus.FAILED, BatchStatus.CANCELLED}:
        raise ValueError(f"END_UNPACK sets failed or cancelled, not {status}")
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip to release")
    return pack(
        {
            "batch": _end_node(batch),
            "unpacking": Key(keys.file_unpacking(batch.source_archive)),
            "status": status,
            "error": "" if error is None else json.dumps(error),
            "now": str(now),
            "expires_at": str(finished_expiry(now)),
            "ttl": session_ttl_ms(),
        }
    )


def cancel_batch_args(batch: BatchRecord, items: Sequence[ConversionRecord], *, now: int) -> Args:
    """``(KEYS, ARGV)`` for `CANCEL_BATCH`: cancel the unfinished `items` of `batch` at `now`."""
    return pack(
        {
            "held": Key(keys.batch_held(batch.id)),
            "now": str(now),
            "expires_at": str(finished_expiry(now)),
            "ttl": session_ttl_ms(),
            "items": [{"id": item.id, **conv_keys(item)} for item in items],
        }
    )


def publish_batch_args(batch: BatchRecord, summary: BatchSummary, *, seen: str, now: int) -> Args:
    """``(KEYS, ARGV)`` for `PUBLISH_BATCH`: the count of `batch` made after event `seen`."""
    return pack(
        {
            "batch": {
                "id": batch.id,
                "key": Key(keys.batch(batch.id)),
                "events": Key(keys.batch_events(batch.id)),
            },
            "session_events": Key(keys.session_events(batch.owner)),
            "summary": summary.model_dump_json(),
            "status": str(batch.status),
            "ttl": session_ttl_ms(),
            "seen": seen,
            "now": str(now),
        }
    )


def finish_batch_args(
    batch: BatchRecord, status: BatchStatus, summary: BatchSummary, *, now: int, expires_at: int
) -> Args:
    """``(KEYS, ARGV)`` for `FINISH_BATCH`: end `batch` as `status` at `now`, until `expires_at`."""
    return pack(
        {
            "batch": _end_node(batch),
            "items": Key(keys.batch_items(batch.id)),
            "held": Key(keys.batch_held(batch.id)),
            "status": status,
            "now": str(now),
            "expires_at": str(expires_at),
            "ttl": session_ttl_ms(),
            "summary": summary.model_dump_json(),
        }
    )


# Release held items of one batch: the number released.
RELEASE_HELD: Final = LIBRARY.function("release_held", args=release_held_args, result=int)

# Create a file batch and its held items, pin their sources and release what fits (the API).
CREATE_BATCH: Final = LIBRARY.function(
    "create_batch", args=create_batch_args, result=CreateBatchOutcome
)

# Store a zip batch `unpacking`, with no items yet, keeping its zip (the API).
STORE_UNPACKING: Final = LIBRARY.function(
    "store_unpacking", args=store_unpacking_args, result=CreateBatchOutcome
)

# Create the held items of a zip batch still unpacking, store what the unpack found and release
# what fits (the unpacking worker).
CREATE_UNPACKED: Final = LIBRARY.function(
    "create_unpacked", args=create_unpacked_args, result=CreateBatchOutcome
)

# End a batch that is still unpacking (failed or cancelled): True, or False when it no longer
# unpacks.
END_UNPACK: Final = LIBRARY.function("end_unpack", args=end_unpack_args, result=bool)

# The API's batch cancel: cancel every unfinished item of a batch; the number still running.
CANCEL_BATCH: Final = LIBRARY.function("cancel_batch", args=cancel_batch_args, result=int)

# The scheduler's batch counts: publish a batch's summary if it changed: True published.
PUBLISH_BATCH: Final = LIBRARY.function("publish_batch", args=publish_batch_args, result=bool)

# The scheduler's batch end: set its final status once every item finished: True, or False when
# it is already final.
FINISH_BATCH: Final = LIBRARY.function("finish_batch", args=finish_batch_args, result=bool)
