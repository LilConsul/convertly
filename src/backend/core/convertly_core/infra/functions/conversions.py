"""The functions that move a conversion through its life (``lua/conversions/``), and their arguments.

The API creates a conversion (`CREATE_CONVERSION`) and cancels it (`CANCEL`); the scheduler hands
queued conversions to the broker round-robin across sessions (``advance``, in
`convertly_scheduler.functions`) and sets their queue positions (`SET_POSITION`). A conversion's
status changes only through `START`, `SUCCEED`, `FINISH`, `CANCEL` and `REQUEUE`; `PROGRESS`
reports how far a running one is. Each of them appends an event to ``conv:{id}:events`` and
``session:{owner}:events``. A worker holds the lease on a conversion while its status is
``in_progress`` and ``worker`` names it, so a worker whose job was taken away (requeued,
cancelled) can no longer finish it.

Pure strings and lists: no Redis import.
"""

import json
from enum import IntEnum
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.common import finished_expiry, flatten, key_map, session_ttl_ms
from convertly_core.infra.functions.events import event_keys
from convertly_core.infra.functions.files import take_file_args
from convertly_core.infra.records import ConversionStatus

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.models import Report
    from convertly_core.infra.functions.loader import Args
    from convertly_core.infra.records import (
        ConversionRecord,
        FileRecord,
        ProgressStage,
        StoredError,
    )


class CreateConversionOutcome(IntEnum):
    """What `CREATE_CONVERSION` did; the values are the codes ``create_conversion`` returns."""

    TOO_MANY_ACTIVE = -2  # the owner has the limit of queued or running conversions
    SOURCE_GONE = 0  # the source is gone, expired or another session's
    CREATED = 1


class CancelOutcome(IntEnum):
    """What `CANCEL` did; the values are the codes ``cancel`` returns."""

    FINISHED = -1  # it had finished already and is left as it is
    GONE = 0  # it expired or never existed
    CANCELLED = 1  # it was queued or held and is cancelled now
    REQUESTED = 2  # it is running: its worker stops it on the cancel request


class StartOutcome(IntEnum):
    """What `START` did; the values are the codes ``start`` returns."""

    CANCEL_REQUESTED = -1  # queued with a cancel request: the caller cancels it
    NOT_DUE = 0  # another delivery runs or ran this attempt, or it finished
    STARTED = 1


def create_conversion_args(
    record: ConversionRecord, *, members: Sequence[str], now: int, limit: int
) -> Args:
    """``(KEYS, ARGV)`` for `CREATE_CONVERSION`: store and queue `record` at `now`.

    `members` are the ids in ``convs:active:{owner}`` as the caller read them; `limit` is the
    active-conversions limit.
    """
    fixed_keys = [
        keys.file(record.source_file),
        keys.file_pins(record.source_file),
        keys.conv(record.id),
        keys.convs_owner(record.owner),
        keys.pending(record.queue, record.owner),
        keys.pending_sessions(record.queue),
        keys.conv_events(record.id),
        keys.session_events(record.owner),
        keys.convs_active(record.owner),
    ]
    argv = [
        record.owner,
        str(now),
        record.id,
        str(record.created_at),
        str(record.expires_at),
        session_ttl_ms(),
        str(limit),
        str(len(members)),
        *members,
        *flatten(record.to_hash()),
    ]
    return [*fixed_keys, *(keys.conv(member) for member in members)], argv


def start_args(conv: ConversionRecord, *, attempt: int, worker: str, now: int) -> Args:
    """``(KEYS, ARGV)`` for `START`: `worker` starts attempt number `attempt` of `conv` at `now`."""
    start_keys = [keys.conv(conv.id), keys.CONVS_RUNNING, *event_keys(conv)]
    return start_keys, [conv.id, str(attempt), worker, str(now), session_ttl_ms()]


def progress_args(
    conv: ConversionRecord, *, worker: str, stage: ProgressStage, step: str | None, percent: int
) -> Args:
    """``(KEYS, ARGV)`` for `PROGRESS`: `worker` reports `stage`, `step` (None for none), `percent`."""
    argv = [conv.id, worker, stage, step or "", str(percent), session_ttl_ms()]
    return [keys.conv(conv.id), *event_keys(conv)], argv


def succeed_args(
    conv: ConversionRecord, result: FileRecord, *, worker: str, now: int, report: Report | None
) -> Args:
    """``(KEYS, ARGV)`` for `SUCCEED`: `worker` stores `result` as `conv`'s result at `now`.

    The conversion then expires `finished_expiry` of `now`, its result should too. `report` is
    what the converter reported, stored as JSON on the conversion; None stores nothing.
    """
    file_keys, file_argv = take_file_args(result)
    succeed_keys = [
        keys.conv(conv.id),
        *file_keys,
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        *event_keys(conv),
        keys.convs_active(conv.owner),
        keys.convs_owner(conv.owner),
    ]
    if conv.reuse_key is not None:
        succeed_keys.append(keys.reuse(conv.owner, conv.reuse_key))
    success_map = {
        "conv": 1,
        "file": 2,
        "files_owner": 3,
        "blob": 4,
        "files_expiry": 5,
        "blobs_orphan": 6,
        "quota": 7,
        "pins": 8,
        "running": 9,
        "conv_events": 10,
        "session_events": 11,
        "active": 12,
        "conv_index": 13,
    }
    if conv.reuse_key is not None:
        success_map["reuse"] = 14
    argv = [
        key_map(success_map),
        conv.id,
        worker,
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
        "" if report is None else report.model_dump_json(),
        "" if conv.reuse_key is None else "1",
        *file_argv,
    ]
    return succeed_keys, argv


def finish_keys(conv: ConversionRecord) -> list[str]:
    """The KEYS of `conv` used by `FINISH`, `CANCEL` and `CANCEL_BATCH`.

    `CANCEL_BATCH` is `convertly_core.infra.functions.batches.CANCEL_BATCH`.
    """
    return [
        keys.conv(conv.id),
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        *event_keys(conv),
        keys.convs_owner(conv.owner),
        keys.convs_active(conv.owner),
    ]


def finish_args(  # noqa: PLR0913 - keyword-only: the finish and its guards
    conv: ConversionRecord,
    status: ConversionStatus,
    *,
    worker: str | None,
    errors: list[StoredError],
    now: int,
    required_status: ConversionStatus | None = None,
) -> Args:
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
    argv = [
        key_map(
            {
                "conv": 1,
                "pins": 2,
                "running": 3,
                "pending": 4,
                "conv_events": 5,
                "session_events": 6,
                "conv_index": 7,
                "active": 8,
            }
        ),
        conv.id,
        status,
        worker or "",
        json.dumps(errors),
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
        required_status or "",
    ]
    return finish_keys(conv), argv


def cancel_args(conv: ConversionRecord, *, now: int) -> Args:
    """``(KEYS, ARGV)`` for `CANCEL`: cancel `conv` at `now` (epoch ms).

    A queued conversion is cancelled then and expires `finished_expiry` of `now`.
    """
    return finish_keys(conv), [
        key_map(
            {
                "conv": 1,
                "pins": 2,
                "running": 3,
                "pending": 4,
                "conv_events": 5,
                "session_events": 6,
                "conv_index": 7,
                "active": 8,
            }
        ),
        conv.id,
        str(now),
        str(finished_expiry(now)),
        session_ttl_ms(),
    ]


def requeue_args(conv: ConversionRecord, *, worker: str | None) -> Args:
    """``(KEYS, ARGV)`` for `REQUEUE`; `worker` None (the scheduler) skips the worker check."""
    requeue_keys = [
        keys.conv(conv.id),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        keys.pending_sessions(conv.queue),
        *event_keys(conv),
    ]
    return requeue_keys, [conv.id, worker or "", conv.owner, session_ttl_ms()]


def repend_args(
    conv: ConversionRecord, *, stream: str, group: str, message_id: str, attempt: int
) -> Args:
    """``(KEYS, ARGV)`` for `REPEND`: release message `message_id` (attempt `attempt` of `conv`)."""
    repend_keys = [
        stream,
        keys.conv(conv.id),
        keys.pending(conv.queue, conv.owner),
        keys.pending_sessions(conv.queue),
    ]
    return repend_keys, [group, message_id, conv.id, str(attempt), conv.owner]


def set_position_args(conv_id: str, owner: str, *, position: int) -> Args:
    """``(KEYS, ARGV)`` for `SET_POSITION`: `owner`'s conversion `conv_id` waits at `position`."""
    position_keys = [keys.conv(conv_id), keys.conv_events(conv_id), keys.session_events(owner)]
    return position_keys, [str(position), conv_id, session_ttl_ms()]


# The API's submit: pin the source, store the conversion and queue it.
CREATE_CONVERSION: Final = LIBRARY.function(
    "create_conversion", args=create_conversion_args, result=CreateConversionOutcome
)

# Start the next attempt.
START: Final = LIBRARY.function("start", args=start_args, result=StartOutcome)

# Report progress of a running conversion: True, or False without the lease.
PROGRESS: Final = LIBRARY.function("progress", args=progress_args, result=bool)

# Store the result and mark the conversion succeeded: True, or False without the lease.
SUCCEED: Final = LIBRARY.function("succeed", args=succeed_args, result=bool)

# Fail or cancel a conversion: True, or False when it may not.
FINISH: Final = LIBRARY.function("finish", args=finish_args, result=bool)

# Cancel a conversion for its owner.
CANCEL: Final = LIBRARY.function("cancel", args=cancel_args, result=CancelOutcome)

# Put a running conversion back at the front of its session's pending list: True, or False
# without the lease.
REQUEUE: Final = LIBRARY.function("requeue", args=requeue_args, result=bool)

# Release a queue message a dead stream consumer held: True put back on its pending list, False
# only acked.
REPEND: Final = LIBRARY.function("repend", args=repend_args, result=bool)

# The scheduler's queue positions: set a waiting conversion's position, emit it when it changed;
# True, or False when it no longer waits.
SET_POSITION: Final = LIBRARY.function("set_position", args=set_position_args, result=bool)
