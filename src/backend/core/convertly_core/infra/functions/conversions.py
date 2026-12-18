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
from convertly_core.infra.functions.common import (
    Key,
    finished_expiry,
    pack,
    session_ttl_ms,
)
from convertly_core.infra.functions.events import emit_keys
from convertly_core.infra.functions.files import take_file_node
from convertly_core.infra.metrics import metrics_node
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


def _emit_node(conv: ConversionRecord) -> dict[str, object]:
    """The node of a conversion whose events a function emits: its id and `emit_keys`."""
    return {"id": conv.id, **emit_keys(conv)}


def create_conversion_args(
    record: ConversionRecord, *, members: Sequence[str], now: int, limit: int
) -> Args:
    """``(KEYS, ARGV)`` for `CREATE_CONVERSION`: store and queue `record` at `now`.

    `members` are the ids in ``convs:active:{owner}`` as the caller read them; `limit` is the
    active-conversions limit.
    """
    return pack(
        {
            "owner": record.owner,
            "now": str(now),
            "limit": str(limit),
            "ttl": session_ttl_ms(),
            "file": {
                "key": Key(keys.file(record.source_file)),
                "pins": Key(keys.file_pins(record.source_file)),
            },
            "conv": {
                **_emit_node(record),
                "hash": record.to_hash(),
                "created_at": str(record.created_at),
                "expires_at": str(record.expires_at),
            },
            "index": Key(keys.convs_owner(record.owner)),
            "pending": Key(keys.pending(record.queue, record.owner)),
            "sessions": Key(keys.pending_sessions(record.queue)),
            "active": Key(keys.convs_active(record.owner)),
            "members": [{"id": member, "key": Key(keys.conv(member))} for member in members],
        }
    )


def start_args(conv: ConversionRecord, *, attempt: int, worker: str, now: int) -> Args:
    """``(KEYS, ARGV)`` for `START`: `worker` starts attempt number `attempt` of `conv` at `now`."""
    return pack(
        {
            "conv": _emit_node(conv),
            "running": Key(keys.CONVS_RUNNING),
            "attempt": str(attempt),
            "worker": worker,
            "now": str(now),
            "ttl": session_ttl_ms(),
            "metrics": metrics_node(),
        }
    )


def progress_args(
    conv: ConversionRecord, *, worker: str, stage: ProgressStage, step: str | None, percent: int
) -> Args:
    """``(KEYS, ARGV)`` for `PROGRESS`: `worker` reports `stage`, `step` (None for none), `percent`."""
    return pack(
        {
            "conv": _emit_node(conv),
            "worker": worker,
            "stage": stage,
            "step": step or "",
            "percent": str(percent),
            "ttl": session_ttl_ms(),
        }
    )


def succeed_args(
    conv: ConversionRecord, result: FileRecord, *, worker: str, now: int, report: Report | None
) -> Args:
    """``(KEYS, ARGV)`` for `SUCCEED`: `worker` stores `result` as `conv`'s result at `now`.

    The conversion then expires `finished_expiry` of `now`, its result should too. `report` is
    what the converter reported, stored as JSON on the conversion; None stores nothing.
    """
    tree: dict[str, object] = {
        "conv": {"id": conv.id, **conv_keys(conv)},
        "file": take_file_node(result),
        "worker": worker,
        "now": str(now),
        "expires_at": str(finished_expiry(now)),
        "ttl": session_ttl_ms(),
        "report": "" if report is None else report.model_dump_json(),
    }
    if conv.reuse_key is not None:
        tree["reuse"] = Key(keys.reuse(conv.owner, conv.reuse_key))
    return pack(tree)


def conv_keys(conv: ConversionRecord) -> dict[str, object]:
    """The named KEYS a finalized conversion needs, in ``finalize``'s field names.

    Also the `metrics_node`, so every finish is counted.
    """
    return {
        **emit_keys(conv),
        "pins": Key(keys.file_pins(conv.source_file)),
        "running": Key(keys.CONVS_RUNNING),
        "pending": Key(keys.pending(conv.queue, conv.owner)),
        "index": Key(keys.convs_owner(conv.owner)),
        "active": Key(keys.convs_active(conv.owner)),
        "metrics": metrics_node(),
    }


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
    return pack(
        {
            "conv": {"id": conv.id, **conv_keys(conv)},
            "status": status,
            "worker": worker or "",
            "errors": json.dumps(errors),
            "now": str(now),
            "expires_at": str(finished_expiry(now)),
            "ttl": session_ttl_ms(),
            "required_status": required_status or "",
        }
    )


def cancel_args(conv: ConversionRecord, *, now: int) -> Args:
    """``(KEYS, ARGV)`` for `CANCEL`: cancel `conv` at `now` (epoch ms).

    A queued conversion is cancelled then and expires `finished_expiry` of `now`.
    """
    return pack(
        {
            "conv": {"id": conv.id, **conv_keys(conv)},
            "now": str(now),
            "expires_at": str(finished_expiry(now)),
            "ttl": session_ttl_ms(),
        }
    )


def requeue_args(conv: ConversionRecord, *, worker: str | None) -> Args:
    """``(KEYS, ARGV)`` for `REQUEUE`; `worker` None (the scheduler) skips the worker check."""
    return pack(
        {
            "conv": _emit_node(conv),
            "running": Key(keys.CONVS_RUNNING),
            "pending": Key(keys.pending(conv.queue, conv.owner)),
            "sessions": Key(keys.pending_sessions(conv.queue)),
            "owner": conv.owner,
            "worker": worker or "",
            "ttl": session_ttl_ms(),
            "metrics": metrics_node(),
        }
    )


def repend_args(
    conv: ConversionRecord, *, stream: str, group: str, message_id: str, attempt: int
) -> Args:
    """``(KEYS, ARGV)`` for `REPEND`: release message `message_id` (attempt `attempt` of `conv`)."""
    return pack(
        {
            "stream": Key(stream),
            "group": group,
            "message_id": message_id,
            "attempt": str(attempt),
            "owner": conv.owner,
            "conv": {"id": conv.id, "key": Key(keys.conv(conv.id))},
            "pending": Key(keys.pending(conv.queue, conv.owner)),
            "sessions": Key(keys.pending_sessions(conv.queue)),
        }
    )


def set_position_args(
    conv_id: str, owner: str, *, position: int, estimated_start: int | None = None
) -> Args:
    """``(KEYS, ARGV)`` for `SET_POSITION`: `owner`'s conversion `conv_id` waits at `position`.

    `estimated_start` (epoch ms) is when it should start; None when unknown.
    """
    return pack(
        {
            "conv": {
                "id": conv_id,
                "key": Key(keys.conv(conv_id)),
                "events": Key(keys.conv_events(conv_id)),
                "session_events": Key(keys.session_events(owner)),
            },
            "position": str(position),
            "estimated_start": "" if estimated_start is None else str(estimated_start),
            "ttl": session_ttl_ms(),
        }
    )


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
