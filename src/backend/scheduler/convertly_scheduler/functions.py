"""The scheduler's own Redis Functions (``lua/scheduler/`` of `convertly_core.infra.functions.LIBRARY`).

Only the scheduler calls these, so their names and argument builders live here; their Lua is in
the one library every service loads. Each function's file documents its ``KEYS``, ``ARGV`` and
reply.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY

if TYPE_CHECKING:
    from convertly_core.infra.functions.loader import Args


def mark_kicked_args(batch_id: str, *, now: int) -> Args:
    """``(KEYS, ARGV)`` for `MARK_KICKED`: the unpack task of `batch_id` was queued at `now`."""
    return [keys.batch(batch_id)], [str(now)]


def advance_args(queue: str, owner: str, conv_id: str | None) -> Args:
    """``(KEYS, ARGV)`` for `ADVANCE`: move past `conv_id` (None: the list was empty)."""
    return [keys.pending_sessions(queue), keys.pending(queue, owner)], [owner, conv_id or ""]


def claim_orphan_args(sha256: str, *, older_than: int | None) -> Args:
    """``(KEYS, ARGV)`` for `CLAIM_ORPHAN`.

    Args:
        sha256: The blob to claim.
        older_than: Claim it only if orphaned at or before this epoch ms; None claims it only
            when Redis has no ``blob:{sha256}`` at all (reconciliation).
    """
    cutoff = "" if older_than is None else str(older_than)
    return [keys.blob(sha256), keys.BLOBS_ORPHAN], [sha256, cutoff]


def drop_stale_running_args(conv_id: str) -> Args:
    """``(KEYS, ARGV)`` for `DROP_STALE_RUNNING`."""
    return [keys.conv(conv_id), keys.CONVS_RUNNING], [conv_id]


# Record that a zip batch's unpack task was queued: True, or False when it moved on or was marked.
MARK_KICKED: Final = LIBRARY.function("mark_kicked", args=mark_kicked_args, result=bool)

# Move a session's round-robin turn past the head of its pending list the scheduler kicked.
ADVANCE: Final = LIBRARY.function("advance", args=advance_args, result=bool)

# Claim a blob for deletion from disk: True claimed, False still in use or not due.
CLAIM_ORPHAN: Final = LIBRARY.function("claim_orphan", args=claim_orphan_args, result=bool)

# Drop a convs:running entry whose conversion is not running: True dropped, False kept.
DROP_STALE_RUNNING: Final = LIBRARY.function(
    "drop_stale_running", args=drop_stale_running_args, result=bool
)
