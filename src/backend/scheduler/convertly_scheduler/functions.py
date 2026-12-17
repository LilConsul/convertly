"""The scheduler's own Redis Functions: the library `SCHEDULER` (``convertly_scheduler``, ``lua/scheduler.lua``).

The scheduler loads it together with the shared `convertly_core.infra.scripts.STATE` at start
(`convertly_scheduler.main`) and runs each constant through `convertly_core.infra.functions.call`;
``scheduler.lua`` documents each function's ``KEYS``, ``ARGV`` and return value. Only the
scheduler calls these and they use no shared helper, so they live here and not in the core.
"""

from typing import Final

from convertly_core.infra import keys
from convertly_core.infra.functions import read_library

SCHEDULER: Final = read_library("convertly_scheduler", "scheduler.lua")

# Extend ``scheduler:lock`` only while the caller holds it.
RENEW_LOCK: Final = SCHEDULER.function("renew_lock")

# Delete ``scheduler:lock`` only while the caller holds it.
RELEASE_LOCK: Final = SCHEDULER.function("release_lock")

# Record that a zip batch's unpack task was queued: 1, or 0 when it moved on or was marked.
MARK_KICKED: Final = SCHEDULER.function("mark_kicked")

# Move a session's round-robin turn past the head of its pending list the scheduler kicked.
ADVANCE: Final = SCHEDULER.function("advance")

# Claim a blob for deletion from disk: 1 claimed, 0 still in use or not due.
CLAIM_ORPHAN: Final = SCHEDULER.function("claim_orphan")

# Drop a convs:running entry whose conversion is not running: 1 dropped, 0 kept.
DROP_STALE_RUNNING: Final = SCHEDULER.function("drop_stale_running")


def advance_args(queue: str, owner: str, conv_id: str | None) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `ADVANCE`: move past `conv_id` (None: the list was empty)."""
    return [keys.pending_sessions(queue), keys.pending(queue, owner)], [owner, conv_id or ""]


def claim_orphan_args(sha256: str, *, older_than: int | None) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `CLAIM_ORPHAN`.

    Args:
        sha256: The blob to claim.
        older_than: Claim it only if orphaned at or before this epoch ms; None claims it only
            when Redis has no ``blob:{sha256}`` at all (reconciliation).
    """
    cutoff = "" if older_than is None else str(older_than)
    return [keys.blob(sha256), keys.BLOBS_ORPHAN], [sha256, cutoff]


def drop_stale_running_args(conv_id: str) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `DROP_STALE_RUNNING`."""
    return [keys.conv(conv_id), keys.CONVS_RUNNING], [conv_id]
