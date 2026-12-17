"""Lua scripts the API, the worker and the scheduler share, and the helpers that build their arguments.

A file reference is taken and released in one place each (`TAKE_FILE`, `RELEASE_FILE`), so every
service keeps ``file:{id}``, its index entries and ``blob:{sha256}.refs`` consistent. Scripts that
need more (the API's upload dedupe, the worker's result) embed `TAKE_FILE_FN` in their own script,
so Redis still applies each as one atomic ``EVAL``. The scheduler deletes a blob from disk only
after `CLAIM_ORPHAN` claimed it. Every key a script touches is passed in ``KEYS``.

The scheduler hands queued conversions to the broker round-robin across sessions
(`ADVANCE`). A conversion's status changes only through `START`, `SUCCEED`, `FINISH`, `CANCEL`
and `REQUEUE`; `PROGRESS` reports how far a running one is. Each of them appends an event to
``conv:{id}:events`` and ``session:{owner}:events`` (`EMIT_FN`). A worker
holds the lease on a conversion while its status is ``in_progress`` and ``worker`` names it, so
a worker whose job was taken away (requeued, cancelled) can no longer finish it.

The script text lives in ``lua/`` next to this module, one ``.lua`` file per script or embedded
function, each documenting its ``KEYS`` and ``ARGV``; this module loads them and joins the embedded
functions to the scripts that use them. Pure strings and lists: no Redis import. What the keys hold
is in ``docs/info/redis-keys.md``.
"""

import json
from enum import IntEnum
from importlib.resources import files
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import BatchStatus, ConversionStatus
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from convertly_core.framework.models import Report
    from convertly_core.infra.records import (
        BatchError,
        BatchRecord,
        ConversionRecord,
        FileRecord,
        ProgressStage,
        StoredError,
    )

# About how many entries each event stream keeps (trimmed with ``MAXLEN ~``).
EVENTS_MAXLEN: Final = 1000

# Where the shared scripts live: ``convertly_core/infra/lua/``.
_PACKAGE: Final = "convertly_core.infra"


def load_lua(package: str, name: str) -> str:
    """The text of ``lua/{name}`` in `package`: every Lua script lives in a ``.lua`` file.

    Each service keeps its own scripts in a ``lua/`` folder next to the module that runs them
    and joins the embedded functions (`EMIT_FN`, ...) to them in Python.
    """
    return (files(package) / "lua" / name).read_text(encoding="utf-8")


# Embedded function: create the file record, index it, take a blob reference and count its size
# against the owner's storage quota.
TAKE_FILE_FN: Final = load_lua(_PACKAGE, "take_file_fn.lua")

# Take a file reference (never touches files:hash).
TAKE_FILE: Final = TAKE_FILE_FN + load_lua(_PACKAGE, "take_file.lua")

# Release a file reference (and its size from the owner's storage quota): 1 released, 0 gone or
# not the owner's, -1 pinned by a conversion.
RELEASE_FILE: Final = load_lua(_PACKAGE, "release_file.lua")

# Claim a blob for deletion from disk: 1 claimed, 0 still in use or not due.
CLAIM_ORPHAN: Final = load_lua(_PACKAGE, "claim_orphan.lua")

# Embedded function: whether a worker holds a conversion's lease.
_HOLDS_FN: Final = load_lua(_PACKAGE, "holds_fn.lua")

# Embedded function: put a session on the round-robin list unless it is already there.
JOIN_ROTATION_FN: Final = load_lua(_PACKAGE, "join_rotation_fn.lua")

# Embedded functions: `emit` appends an event to the conversion's and the session's streams,
# `append_event` to one stream.
EMIT_FN: Final = load_lua(_PACKAGE, "emit_fn.lua").replace("{{EVENTS_MAXLEN}}", str(EVENTS_MAXLEN))

# Embedded functions: `keep_listed` adds a finished conversion back to its owner's index and
# extends the index; `expire_not_before` makes a key live at least until a time.
KEEP_LISTED_FN: Final = load_lua(_PACKAGE, "keep_listed_fn.lua")

# Embedded function: drop the listed active-set members whose conversion is gone or finished.
PRUNE_ACTIVE_FN: Final = load_lua(_PACKAGE, "prune_active_fn.lua")

# Embedded function: cancel one conversion (`cancel`, `cancel_at` for `cancel_args`' layout).
CANCEL_FN: Final = load_lua(_PACKAGE, "cancel_fn.lua")

# Start the next attempt: 1 started, 0 not this attempt's turn, -1 queued with a cancel request.
START: Final = EMIT_FN + load_lua(_PACKAGE, "start.lua")

# Store the result and mark the conversion succeeded: 1, or 0 without the lease.
SUCCEED: Final = (
    EMIT_FN + TAKE_FILE_FN + _HOLDS_FN + KEEP_LISTED_FN + load_lua(_PACKAGE, "succeed.lua")
)

# Fail or cancel a conversion: 1, or 0 when it may not.
FINISH: Final = EMIT_FN + _HOLDS_FN + KEEP_LISTED_FN + load_lua(_PACKAGE, "finish.lua")

# Cancel a conversion for its owner: 'cancelled', 'requested', or its finished status ('' gone).
CANCEL: Final = EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua(_PACKAGE, "cancel.lua")

# Put a running conversion back at the front of its session's pending list: 1, or 0 without the
# lease.
REQUEUE: Final = EMIT_FN + _HOLDS_FN + JOIN_ROTATION_FN + load_lua(_PACKAGE, "requeue.lua")

# Report progress of a running conversion: 1, or 0 without the lease.
PROGRESS: Final = EMIT_FN + _HOLDS_FN + load_lua(_PACKAGE, "progress.lua")

# Drop a convs:running entry whose conversion is not running: 1 dropped, 0 kept.
DROP_STALE_RUNNING: Final = load_lua(_PACKAGE, "drop_stale_running.lua")

# Release a queue message a dead stream consumer held: 1 put back on its pending list, 0 acked.
REPEND: Final = JOIN_ROTATION_FN + load_lua(_PACKAGE, "repend.lua")

# Move a session's round-robin turn past the head of its pending list the scheduler kicked.
ADVANCE: Final = load_lua(_PACKAGE, "advance.lua")

# Embedded functions: release held batch items into the owner's free active slots
# (`release_held`, `release_held_at` for `release_held_args`' layout). Joined with the
# functions it calls, so a script embeds just this.
RELEASE_HELD_FN: Final = (
    JOIN_ROTATION_FN + EMIT_FN + PRUNE_ACTIVE_FN + load_lua(_PACKAGE, "release_held_fn.lua")
)

# Release held items of one batch: the number released.
RELEASE_HELD: Final = RELEASE_HELD_FN + load_lua(_PACKAGE, "release_held.lua")

# Embedded function: count a new batch among its owner's open batches, within the open-batches
# limit, and list it.
OPEN_BATCH_FN: Final = load_lua(_PACKAGE, "open_batch_fn.lua")

# Embedded function: whether a file is its owner's and unexpired.
_LIVE_FILE_FN: Final = load_lua(_PACKAGE, "live_file_fn.lua")

# Embedded functions: check a batch's sources and store its new items held. Joined with the
# functions they call (release held items too), so a script embeds just this.
_ITEMS_FN: Final = (
    RELEASE_HELD_FN + KEEP_LISTED_FN + _LIVE_FILE_FN + load_lua(_PACKAGE, "add_items_fn.lua")
)

# Create a file batch and its held items, pin their sources and release what fits: a
# `CreateBatchOutcome` (the API).
CREATE_BATCH: Final = _ITEMS_FN + OPEN_BATCH_FN + load_lua(_PACKAGE, "create_batch.lua")

# Store a zip batch `unpacking`, with no items yet, keeping its zip: a `CreateBatchOutcome`
# (the API).
STORE_UNPACKING: Final = OPEN_BATCH_FN + _LIVE_FILE_FN + load_lua(_PACKAGE, "store_unpacking.lua")

# Create the held items of a zip batch still unpacking, store what the unpack found and release
# what fits: a `CreateBatchOutcome` (the unpacking worker).
CREATE_UNPACKED: Final = _ITEMS_FN + load_lua(_PACKAGE, "create_unpacked.lua")

# Embedded function: what every batch's end shares (leave the open sets, emit
# `done`, expire), used by END_UNPACK and the scheduler's finish_batch.lua. Joined with the
# functions it calls, so a script embeds just this.
END_BATCH_FN: Final = EMIT_FN + KEEP_LISTED_FN + load_lua(_PACKAGE, "end_batch_fn.lua")

# End a batch that is still unpacking (failed or cancelled): 1, or 0 when it no longer unpacks.
END_UNPACK: Final = END_BATCH_FN + load_lua(_PACKAGE, "end_unpack.lua")

# Take a zip entry's file under its derived id, within the storage quota, while its batch unpacks,
# recording how far the batch extracted: a `TakeUploadOutcome`.
TAKE_UPLOAD: Final = TAKE_FILE_FN + load_lua(_PACKAGE, "take_upload.lua")


class CreateBatchOutcome(IntEnum):
    """What `CREATE_BATCH`, `STORE_UNPACKING` or `CREATE_UNPACKED` did: the codes they return."""

    TOO_MANY_OPEN = -2
    SOURCE_GONE = 0
    CREATED = 1
    NOT_UNPACKING = 2


class TakeUploadOutcome(IntEnum):
    """What `TAKE_UPLOAD` did; the values are the codes ``take_upload.lua`` returns."""

    NOT_UNPACKING = -2
    OVER_QUOTA = -1
    EXISTS = 0
    TAKEN = 1


def release_held_args(  # noqa: PLR0913 - keyword-only: the limit and the clock
    owner: str,
    batch_id: str,
    head: Sequence[str],
    records: Mapping[str, ConversionRecord],
    active_members: Sequence[str],
    *,
    limit: int,
    now: int,
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `RELEASE_HELD`, laid out as ``release_held_at`` reads them.

    `head` is the head of ``batch:{id}:held`` as read (up to `limit` ids), `records` the
    conversions of those ids that still exist, `active_members` the ids in
    ``convs:active:{owner}``. A gone id is passed too, so the script pops it; its queue keys are
    never written, so any queue's will do. A script that releases after its own work (the
    API's create_batch) appends these after its own KEYS and ARGV.
    """
    script_keys: list[str] = [
        keys.convs_active(owner),
        keys.batch_held(batch_id),
        keys.session_events(owner),
        keys.batch(batch_id),
        *(keys.conv(member) for member in active_members),
    ]
    for conv_id in head:
        conv = records.get(conv_id)
        queue = "fast" if conv is None else conv.queue
        script_keys.extend(
            [
                keys.conv(conv_id),
                keys.conv_events(conv_id),
                keys.pending(queue, owner),
                keys.pending_sessions(queue),
            ]
        )
    argv = [
        owner,
        str(limit),
        session_ttl_ms(),
        str(now),
        str(len(active_members)),
        *active_members,
        *head,
    ]
    return script_keys, argv


def flatten(fields: dict[str, str]) -> list[str]:
    """A hash as the flat field/value list ``HSET`` takes."""
    return [item for pair in fields.items() for item in pair]


def take_file_args(record: FileRecord) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `TAKE_FILE` (and for scripts embedding `TAKE_FILE_FN`)."""
    file_keys = [
        keys.file(record.id),
        keys.files_owner(record.owner),
        keys.blob(record.sha256),
        keys.FILES_EXPIRY,
        keys.BLOBS_ORPHAN,
        keys.quota(record.owner),
    ]
    argv = [
        record.id,
        str(record.created_at),
        str(record.expires_at),
        record.sha256,
        str(record.size),
        *flatten(record.to_hash()),
    ]
    return file_keys, argv


def release_file_args(
    file_id: str,
    *,
    owner: str | None,
    sha256: str,
    now: int,
    file_owner: str | None = None,
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `RELEASE_FILE`.

    Args:
        file_id: The file to release.
        owner: Release only if the file belongs to this owner; None skips the check (the
            scheduler's expiry sweep).
        sha256: The file's blob.
        now: Epoch milliseconds, the score in ``blobs:orphan``.
        file_owner: Whose indexes and storage quota hold the file, for the key names. Defaults to `owner`; the
            scheduler, which has no `owner`, passes the record's owner.

    Raises:
        ValueError: Neither `owner` nor `file_owner` is given.
    """
    index_owner = file_owner if file_owner is not None else owner
    if index_owner is None:
        raise ValueError("release_file_args needs an owner or a file_owner to name the indexes")
    release_keys = [
        keys.file(file_id),
        keys.file_pins(file_id),
        keys.FILES_EXPIRY,
        keys.files_owner(index_owner),
        keys.files_hash(index_owner, sha256),
        keys.blob(sha256),
        keys.BLOBS_ORPHAN,
        keys.quota(index_owner),
        keys.file_unpacking(file_id),
    ]
    return release_keys, [file_id, owner or "", str(now), sha256]


def take_upload_args(record: FileRecord, *, index: int, quota: int) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `TAKE_UPLOAD`: take `record`, entry `index` of its batch's zip.

    Taken unless its id exists, within `quota` bytes, while ``record.batch`` still unpacks.

    Raises:
        ValueError: `record` belongs to no batch.
    """
    if record.batch is None:
        raise ValueError(f"File {record.id} belongs to no batch to record its extraction in")
    file_keys, argv = take_file_args(record)
    return [*file_keys, keys.batch(record.batch)], [str(quota), str(index), *argv]


def claim_orphan_args(sha256: str, *, older_than: int | None) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `CLAIM_ORPHAN`.

    Args:
        sha256: The blob to claim.
        older_than: Claim it only if orphaned at or before this epoch ms; None claims it only
            when Redis has no ``blob:{sha256}`` at all (reconciliation).
    """
    cutoff = "" if older_than is None else str(older_than)
    return [keys.blob(sha256), keys.BLOBS_ORPHAN], [sha256, cutoff]


def event_keys(conv: ConversionRecord) -> list[str]:
    """The two event streams a script emitting for `conv` writes: its own, then its session's."""
    return [keys.conv_events(conv.id), keys.session_events(conv.owner)]


def session_ttl_ms() -> str:
    """The lifetime of a session's event stream (the session TTL) as the ARGV of an emitting script."""
    return str(settings.session_ttl_seconds * 1000)


def finished_expiry(now: int) -> int:
    """When a conversion finished at `now` (epoch ms) expires, with its result: FILE_TTL later."""
    return now + settings.file_ttl_seconds * 1000


def start_args(
    conv: ConversionRecord, *, attempt: int, worker: str, now: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `START`: `worker` starts attempt number `attempt` of `conv` at `now`."""
    script_keys = [keys.conv(conv.id), keys.CONVS_RUNNING, *event_keys(conv)]
    return script_keys, [conv.id, str(attempt), worker, str(now), session_ttl_ms()]


def progress_args(
    conv: ConversionRecord, *, worker: str, stage: ProgressStage, step: str | None, percent: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `PROGRESS`: `worker` reports `stage`, `step` (None for none) and `percent`."""
    script_keys = [keys.conv(conv.id), *event_keys(conv)]
    argv = [conv.id, worker, stage, step or "", str(percent), session_ttl_ms()]
    return script_keys, argv


def succeed_args(
    conv: ConversionRecord, result: FileRecord, *, worker: str, now: int, report: Report | None
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `SUCCEED`: `worker` stores `result` as `conv`'s result at `now`.

    The conversion then expires `finished_expiry` of `now`, its result should too. `report` is
    what the converter reported, stored as JSON on the conversion; None stores nothing.
    """
    file_keys, file_argv = take_file_args(result)
    script_keys = [
        keys.conv(conv.id),
        *file_keys,
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        *event_keys(conv),
        keys.convs_active(conv.owner),
    ]
    if conv.reuse_key is not None:
        script_keys.append(keys.reuse(conv.owner, conv.reuse_key))
    script_keys.append(keys.convs_owner(conv.owner))
    expires_at = str(finished_expiry(now))
    report_json = "" if report is None else report.model_dump_json()
    argv = [conv.id, worker, str(now), expires_at, session_ttl_ms(), report_json, *file_argv]
    return script_keys, argv


def finish_args(  # noqa: PLR0913 - keyword-only: the finish and its guards
    conv: ConversionRecord,
    status: ConversionStatus,
    *,
    worker: str | None,
    errors: list[StoredError],
    now: int,
    required_status: ConversionStatus | None = None,
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `FINISH`.

    Args:
        conv: The conversion to finish.
        status: ``failed`` or ``cancelled``.
        worker: The worker that must hold the lease; None for the API and the scheduler.
        errors: Why it failed (stored as JSON).
        now: Epoch milliseconds, the ``finished_at``; the conversion expires
            `finished_expiry` of it.
        required_status: Finish only a conversion still in this status (None: any unfinished
            one); a stale view of a conversion that has since moved on then changes nothing.

    Raises:
        ValueError: `status` is not ``failed`` or ``cancelled``.
    """
    if status not in {ConversionStatus.FAILED, ConversionStatus.CANCELLED}:
        raise ValueError(f"FINISH sets failed or cancelled, not {status}")
    script_keys = [
        keys.conv(conv.id),
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        *event_keys(conv),
        keys.convs_owner(conv.owner),
        keys.convs_active(conv.owner),
    ]
    argv = [
        conv.id,
        status,
        worker or "",
        json.dumps(errors),
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
        required_status or "",
    ]
    return script_keys, argv


def cancel_args(conv: ConversionRecord, *, now: int) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `CANCEL`: cancel `conv` at `now` (epoch ms).

    A queued conversion is cancelled then and expires `finished_expiry` of `now`.
    """
    script_keys = [
        keys.conv(conv.id),
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        *event_keys(conv),
        keys.convs_owner(conv.owner),
        keys.convs_active(conv.owner),
    ]
    return script_keys, [conv.id, str(now), str(finished_expiry(now)), session_ttl_ms()]


def drop_stale_running_args(conv_id: str) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `DROP_STALE_RUNNING`."""
    return [keys.conv(conv_id), keys.CONVS_RUNNING], [conv_id]


def requeue_args(conv: ConversionRecord, *, worker: str | None) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `REQUEUE`; `worker` None (the scheduler) skips the worker check."""
    script_keys = [
        keys.conv(conv.id),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        keys.pending_sessions(conv.queue),
        *event_keys(conv),
    ]
    return script_keys, [conv.id, worker or "", conv.owner, session_ttl_ms()]


def advance_args(queue: str, owner: str, conv_id: str | None) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `ADVANCE`: move past `conv_id` (None: the list was empty)."""
    return [keys.pending_sessions(queue), keys.pending(queue, owner)], [owner, conv_id or ""]


def repend_args(
    conv: ConversionRecord, *, stream: str, group: str, message_id: str, attempt: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `REPEND`: release message `message_id` (attempt `attempt` of `conv`)."""
    script_keys = [
        stream,
        keys.conv(conv.id),
        keys.pending(conv.queue, conv.owner),
        keys.pending_sessions(conv.queue),
    ]
    return script_keys, [group, message_id, conv.id, str(attempt), conv.owner]


def _items_layout(
    items: Sequence[ConversionRecord],
) -> tuple[list[str], list[str], list[str]]:
    """The sources, KEYS and ARGV of `items` as ``add_items_fn.lua`` lays them out."""
    sources = list(dict.fromkeys(item.source_file for item in items))
    source_index = {source: position for position, source in enumerate(sources, start=1)}
    item_keys = [key for source in sources for key in (keys.file(source), keys.file_pins(source))]
    item_keys += [key for item in items for key in (keys.conv(item.id), keys.conv_events(item.id))]
    item_argv = [
        json.dumps(
            {"id": item.id, "hash": item.to_hash(), "source": source_index[item.source_file]}
        )
        for item in items
    ]
    return sources, item_keys, item_argv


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
) -> tuple[list[str], list[str]]:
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
    sources, item_keys, item_argv = _items_layout(items)
    release_keys, release_argv = _release_new(batch, items, active_members, active_limit, now)
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(owner),
        keys.convs_owner(owner),
        keys.session_events(owner),
        keys.batches_open_owner(owner),
        *item_keys,
        *(keys.batch(open_id) for open_id in open_batches),
        *release_keys,
    ]
    argv = [
        owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        _batch_json(batch),
        _latest_expiry(items, now),
        str(len(sources)),
        str(len(items)),
        str(len(open_batches)),
        json.dumps(list(order)),
        *item_argv,
        *open_batches,
        *release_argv,
    ]
    return script_keys, argv


def store_unpacking_args(
    batch: BatchRecord, *, open_batches: Sequence[str], now: int, open_limit: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `STORE_UNPACKING`: store the zip batch `batch` ``unpacking``.

    `open_batches` are the ids in ``batches:open:{owner}``, as the caller read them.

    Raises:
        ValueError: `batch` has no zip.
    """
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip to unpack")
    owner = batch.owner
    script_keys = [
        keys.batch(batch.id),
        keys.BATCHES_OPEN,
        keys.batches_owner(owner),
        keys.batches_open_owner(owner),
        keys.file(batch.source_archive),
        keys.file_unpacking(batch.source_archive),
        *(keys.batch(open_id) for open_id in open_batches),
    ]
    argv = [
        owner,
        str(now),
        session_ttl_ms(),
        str(open_limit),
        _batch_json(batch),
        str(len(open_batches)),
        *open_batches,
    ]
    return script_keys, argv


def create_unpacked_args(  # noqa: PLR0913 - keyword-only: what the caller read and the limit
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    order: Sequence[str],
    *,
    active_members: Sequence[str],
    now: int,
    active_limit: int,
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `CREATE_UNPACKED`: store the unpacked zip batch `batch`, its `items`.

    Arguments as `create_batch_args`; the batch counts among the open batches already.

    Raises:
        ValueError: `batch` has no zip.
    """
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip it was unpacked from")
    owner = batch.owner
    sources, item_keys, item_argv = _items_layout(items)
    release_keys, release_argv = _release_new(batch, items, active_members, active_limit, now)
    script_keys = [
        keys.batch(batch.id),
        keys.batch_items(batch.id),
        keys.batch_held(batch.id),
        keys.convs_owner(owner),
        keys.session_events(owner),
        keys.file_unpacking(batch.source_archive),
        *item_keys,
        *release_keys,
    ]
    argv = [
        owner,
        str(now),
        session_ttl_ms(),
        _batch_json(batch),
        _latest_expiry(items, now),
        str(len(sources)),
        str(len(items)),
        json.dumps(list(order)),
        *item_argv,
        *release_argv,
    ]
    return script_keys, argv


def _release_new(
    batch: BatchRecord,
    items: Sequence[ConversionRecord],
    active_members: Sequence[str],
    active_limit: int,
    now: int,
) -> tuple[list[str], list[str]]:
    """`release_held_args` for the first `active_limit` of a batch's new `items`."""
    return release_held_args(
        batch.owner,
        batch.id,
        [item.id for item in items[:active_limit]],
        {item.id: item for item in items},
        active_members,
        limit=active_limit,
        now=now,
    )


def end_unpack_args(
    batch: BatchRecord, status: BatchStatus, error: BatchError | None, *, now: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `END_UNPACK`: end `batch` as `status` at `now`, with `error` if any.

    The batch expires `finished_expiry` of `now`.

    Raises:
        ValueError: `status` is not ``failed`` or ``cancelled``, or `batch` has no zip.
    """
    if status not in {BatchStatus.FAILED, BatchStatus.CANCELLED}:
        raise ValueError(f"END_UNPACK sets failed or cancelled, not {status}")
    if batch.source_archive is None:
        raise ValueError(f"Batch {batch.id} has no zip to release")
    script_keys = [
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
    return script_keys, argv
