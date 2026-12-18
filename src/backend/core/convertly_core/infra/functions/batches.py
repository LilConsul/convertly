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
    KeyTree,
    finished_expiry,
    named_keys,
    session_ttl_ms,
)
from convertly_core.infra.functions.conversions import conv_keys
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
    ``convs:active:{owner}``. A gone id is passed too, so the function pops it; its queue keys are never written, so any
    queue's will do.
    """
    tree = _release_keys(owner, batch_id, head, records, active_members)
    batch_keys, key_index = named_keys(tree)
    return batch_keys, [key_index, _release_data(owner, head, active_members, limit, now)]


def _items_layout(
    items: Sequence[ConversionRecord],
) -> tuple[list[KeyTree], list[KeyTree], list[dict[str, object]]]:
    """Named source and conversion KEYS, plus the item data for `add_items`."""
    sources = list(dict.fromkeys(item.source_file for item in items))
    source_index = {source: position for position, source in enumerate(sources, start=1)}
    source_keys: list[KeyTree] = [
        {"file": keys.file(source), "pins": keys.file_pins(source)} for source in sources
    ]
    item_keys: list[KeyTree] = [
        {"key": keys.conv(item.id), "events": keys.conv_events(item.id)} for item in items
    ]
    item_data: list[dict[str, object]] = [
        {"id": item.id, "hash": item.to_hash(), "source": source_index[item.source_file]}
        for item in items
    ]
    return source_keys, item_keys, item_data


def _release_keys(
    owner: str,
    batch_id: str,
    head: Sequence[str],
    records: Mapping[str, ConversionRecord],
    active_members: Sequence[str],
) -> KeyTree:
    candidates: list[KeyTree] = []
    for conv_id in head:
        conv = records.get(conv_id)
        queue = "fast" if conv is None else conv.queue
        candidates.append(
            {
                "conv": keys.conv(conv_id),
                "events": keys.conv_events(conv_id),
                "pending": keys.pending(queue, owner),
                "sessions": keys.pending_sessions(queue),
            }
        )
    return {
        "active": keys.convs_active(owner),
        "held": keys.batch_held(batch_id),
        "session_events": keys.session_events(owner),
        "batch": keys.batch(batch_id),
        "members": [keys.conv(member) for member in active_members],
        "candidates": candidates,
    }


def _release_data(
    owner: str, candidates: Sequence[str], members: Sequence[str], limit: int, now: int
) -> str:
    return json.dumps(
        {
            "owner": owner,
            "limit": str(limit),
            "ttl": session_ttl_ms(),
            "now": str(now),
            "members": list(members),
            "candidates": list(candidates),
        }
    )


def _batch_json(batch: BatchRecord) -> str:
    return json.dumps({"id": batch.id, "hash": batch.to_hash()})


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
    owner = batch.owner
    source_keys, item_keys, item_data = _items_layout(items)
    release_keys, release_data = _release_new(batch, items, active_members, active_limit, now)
    key_tree: dict[str, KeyTree] = {
        "batch": keys.batch(batch.id),
        "batch_items": keys.batch_items(batch.id),
        "held": keys.batch_held(batch.id),
        "batches_open": keys.BATCHES_OPEN,
        "batches_owner": keys.batches_owner(owner),
        "convs_owner": keys.convs_owner(owner),
        "session_events": keys.session_events(owner),
        "batches_open_owner": keys.batches_open_owner(owner),
        "items": {"sources": source_keys, "conversions": item_keys},
        "open_batches": [{"key": keys.batch(open_id)} for open_id in open_batches],
        "release": release_keys,
    }
    batch_keys, key_index = named_keys(key_tree)
    argv = [
        key_index,
        owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        _batch_json(batch),
        _latest_expiry(items, now),
        json.dumps(item_data),
        json.dumps(list(order)),
        json.dumps(list(open_batches)),
        release_data,
    ]
    return batch_keys, argv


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
    owner = batch.owner
    key_tree: dict[str, KeyTree] = {
        "batch": keys.batch(batch.id),
        "batches_open": keys.BATCHES_OPEN,
        "batches_owner": keys.batches_owner(owner),
        "batches_open_owner": keys.batches_open_owner(owner),
        "zip": keys.file(batch.source_archive),
        "zip_unpacking": keys.file_unpacking(batch.source_archive),
        "open_batches": [{"key": keys.batch(open_id)} for open_id in open_batches],
    }
    batch_keys, key_index = named_keys(key_tree)
    argv = [
        key_index,
        owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        _batch_json(batch),
        json.dumps(list(open_batches)),
    ]
    return batch_keys, argv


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
    owner = batch.owner
    source_keys, item_keys, item_data = _items_layout(items)
    release_keys, release_data = _release_new(batch, items, active_members, active_limit, now)
    key_tree: dict[str, KeyTree] = {
        "batch": keys.batch(batch.id),
        "batch_items": keys.batch_items(batch.id),
        "held": keys.batch_held(batch.id),
        "convs_owner": keys.convs_owner(owner),
        "session_events": keys.session_events(owner),
        "zip_unpacking": keys.file_unpacking(batch.source_archive),
        "items": {"sources": source_keys, "conversions": item_keys},
        "release": release_keys,
    }
    batch_keys, key_index = named_keys(key_tree)
    argv = [
        key_index,
        owner,
        str(now),
        session_ttl_ms(),
        _batch_json(batch),
        _latest_expiry(items, now),
        json.dumps(item_data),
        json.dumps(list(order)),
        release_data,
    ]
    return batch_keys, argv


def _release_new(
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    active_members: Sequence[str],
    active_limit: int,
    now: int,
) -> tuple[KeyTree, str]:
    """The named KEYS and data for releasing the first eligible items of a new batch."""
    candidates = [item.id for item in items[:active_limit]]
    records = {item.id: item for item in items}
    return (
        _release_keys(batch.owner, batch.id, candidates, records, active_members),
        _release_data(batch.owner, candidates, active_members, active_limit, now),
    )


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
    batch_keys = [
        keys.batch(batch.id),
        keys.batch_events(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_open_owner(batch.owner),
        keys.batches_owner(batch.owner),
        keys.session_events(batch.owner),
        keys.file_unpacking(batch.source_archive),
    ]
    argv = [
        batch.id,
        status,
        "" if error is None else json.dumps(error),
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
    ]
    return batch_keys, argv


def cancel_batch_args(batch: BatchRecord, items: Sequence[ConversionRecord], *, now: int) -> Args:
    """``(KEYS, ARGV)`` for `CANCEL_BATCH`: cancel the unfinished `items` of `batch` at `now`."""
    batch_keys, key_index = named_keys(
        {"held": keys.batch_held(batch.id), "items": [conv_keys(item) for item in items]}
    )
    argv = [
        key_index,
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
        *(item.id for item in items),
    ]
    return batch_keys, argv


def publish_batch_args(batch: BatchRecord, summary: BatchSummary, *, seen: str, now: int) -> Args:
    """``(KEYS, ARGV)`` for `PUBLISH_BATCH`: the count of `batch` made after event `seen`."""
    batch_keys = [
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
    return batch_keys, argv


def finish_batch_args(
    batch: BatchRecord, status: BatchStatus, summary: BatchSummary, *, now: int, expires_at: int
) -> Args:
    """``(KEYS, ARGV)`` for `FINISH_BATCH`: end `batch` as `status` at `now`, until `expires_at`."""
    batch_keys = [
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
    return batch_keys, argv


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
