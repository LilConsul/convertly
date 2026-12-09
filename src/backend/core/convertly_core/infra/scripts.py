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

Pure strings and lists: no Redis import. What the keys hold is in ``docs/info/redis-keys.md``.
"""

import json
from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionStatus

if TYPE_CHECKING:
    from convertly_core.infra.records import (
        ConversionRecord,
        FileRecord,
        ProgressStage,
        StoredError,
    )

# About how many entries each event stream keeps (trimmed with ``MAXLEN ~``).
EVENTS_MAXLEN: Final = 1000

# A Lua function other scripts embed: create the file record, index it and take a blob reference.
# `fields` is the file hash's flat field/value list; `created_at` and `expires_at` are epoch ms.
TAKE_FILE_FN: Final = """
local function take_file(file_key, owner_key, blob_key, expiry_key, orphan_key,
                         id, created_at, expires_at, sha256, size, fields)
  redis.call('HSET', file_key, unpack(fields))
  redis.call('ZADD', owner_key, created_at, id)
  redis.call('HINCRBY', blob_key, 'refs', 1)
  redis.call('HSETNX', blob_key, 'size', size)
  redis.call('HSETNX', blob_key, 'created_at', created_at)
  redis.call('ZADD', expiry_key, expires_at, id)
  redis.call('ZREM', orphan_key, sha256)
end
"""

# Take a file reference. It never touches files:hash (upload dedupe belongs to the API).
# KEYS: file:{id}, files:owner:{owner}, blob:{sha}, files:expiry, blobs:orphan
# ARGV: id, created_at, expires_at, sha256, size, then the file hash's field/value pairs.
TAKE_FILE: Final = (
    TAKE_FILE_FN
    + """
take_file(KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5],
          ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], {unpack(ARGV, 6)})
return 1
"""
)

# Release a file reference: 1 released, 0 gone or not the owner's, -1 pinned by a conversion.
# At 0 references the blob waits in blobs:orphan for the cleanup job.
# KEYS: file:{id}, file:{id}:pins, files:expiry, files:owner:{owner}, files:hash:{owner}:{sha},
#       blob:{sha}, blobs:orphan
# ARGV: id, owner to check ('' skips the check), now, sha256
RELEASE_FILE: Final = """
local owner = redis.call('HGET', KEYS[1], 'owner')
if not owner then return 0 end
if ARGV[2] ~= '' and owner ~= ARGV[2] then return 0 end
if redis.call('SCARD', KEYS[2]) > 0 then return -1 end
redis.call('DEL', KEYS[1])
redis.call('ZREM', KEYS[3], ARGV[1])
redis.call('ZREM', KEYS[4], ARGV[1])
if redis.call('GET', KEYS[5]) == ARGV[1] then redis.call('DEL', KEYS[5]) end
if redis.call('HINCRBY', KEYS[6], 'refs', -1) <= 0 then
  redis.call('ZADD', KEYS[7], ARGV[3], ARGV[4])
end
return 1
"""

# Claim a blob for deletion from disk: 1 claimed (its blob:{sha} and orphan entry are gone, the
# caller deletes the bytes next), 0 still in use or not due. With a cutoff (the orphan sweep) the
# blob must have refs <= 0 and have been orphaned at or before the cutoff; a blob back in use is
# taken off blobs:orphan. Without one ('', reconciliation of a file Redis does not know) it is
# claimed only while no blob:{sha} exists. An upload of the same content (TAKE_FILE) in between
# raises refs and removes the orphan entry, so it rescues the blob.
# KEYS: blob:{sha}, blobs:orphan   ARGV: sha256, cutoff (epoch ms) or ''
CLAIM_ORPHAN: Final = """
if ARGV[2] == '' then
  if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
  redis.call('ZREM', KEYS[2], ARGV[1])
  return 1
end
local refs = tonumber(redis.call('HGET', KEYS[1], 'refs') or '0')
if refs > 0 then
  redis.call('ZREM', KEYS[2], ARGV[1])
  return 0
end
local score = redis.call('ZSCORE', KEYS[2], ARGV[1])
if not score or tonumber(score) > tonumber(ARGV[2]) then return 0 end
redis.call('DEL', KEYS[1])
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
"""

# A Lua function the conversion scripts embed: whether `worker` holds the lease ('' skips the
# worker check, for the API and the scheduler).
_HOLDS_FN: Final = """
local function holds(conv_key, worker)
  if redis.call('HGET', conv_key, 'status') ~= 'in_progress' then return false end
  return worker == '' or redis.call('HGET', conv_key, 'worker') == worker
end
"""

# A Lua function the scripts that queue a conversion embed (the API's submit, `REQUEUE`): put
# the session on the round-robin list unless it is already there (each session once).
JOIN_ROTATION_FN: Final = """
local function join_rotation(sessions_key, owner)
  if not redis.call('LPOS', sessions_key, owner) then redis.call('RPUSH', sessions_key, owner) end
end
"""

# A Lua function the scripts that emit an event embed: append `fields` (a flat field/value list)
# to the conversion's stream and to its session's stream. The conversion's stream lives until the
# conversion expires, the session's stream as long as the session (`session_ttl_ms`).
EMIT_FN: Final = f"""
local function emit(conv_key, conv_events, session_events, session_ttl_ms, fields)
  redis.call('XADD', conv_events, 'MAXLEN', '~', {EVENTS_MAXLEN}, '*', unpack(fields))
  local expires_at = redis.call('HGET', conv_key, 'expires_at')
  if expires_at then redis.call('PEXPIREAT', conv_events, expires_at) end
  redis.call('XADD', session_events, 'MAXLEN', '~', {EVENTS_MAXLEN}, '*', unpack(fields))
  redis.call('PEXPIRE', session_events, session_ttl_ms)
end
"""

# Start the next attempt: 1 started, 0 not this attempt's turn (already ran, a later one is
# due, or finished), -1 a queued conversion with a cancel request (nothing changes; the caller
# cancels it). A running one with a cancel request is stopped by its own worker, so a copy of
# its attempt is skipped like any other duplicate.
# Emits a ``progress`` / ``converting`` event.
# KEYS: conv:{id}, convs:running, conv:{id}:events, session:{owner}:events
# ARGV: conv id, attempt, worker, now, session TTL (ms)
START: Final = (
    EMIT_FN
    + """
local status = redis.call('HGET', KEYS[1], 'status')
if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
if status == 'not_started' and redis.call('HGET', KEYS[1], 'cancel') == '1' then return -1 end
local attempts = tonumber(redis.call('HGET', KEYS[1], 'attempts') or '0')
if attempts ~= tonumber(ARGV[2]) - 1 then return 0 end
redis.call('HSET', KEYS[1], 'status', 'in_progress', 'attempts', ARGV[2], 'worker', ARGV[3],
  'started_at', ARGV[4], 'stage', 'converting', 'percent', 0)
redis.call('HDEL', KEYS[1], 'queue_position', 'step')
redis.call('ZADD', KEYS[2], ARGV[4], ARGV[1])
emit(KEYS[1], KEYS[3], KEYS[4], ARGV[5],
     {'event', 'progress', 'conversion_id', ARGV[1], 'stage', 'converting', 'percent', '0'})
return 1
"""
)

# Store the result, mark the conversion succeeded, unpin its source and let it expire: 1, or 0
# when the worker no longer holds the lease (then nothing changes, the result is not stored).
# Emits a ``done`` / ``succeeded`` event.
# KEYS: conv:{id}, the TAKE_FILE keys, file:{source}:pins, convs:running,
#       conv:{id}:events, session:{owner}:events,
#       and reuse:{owner}:{reuse_key} when the conversion has a reuse key
# ARGV: conv id, worker, now, expires_at, session TTL (ms), then the TAKE_FILE arguments of
#       the result.
SUCCEED: Final = (
    EMIT_FN
    + TAKE_FILE_FN
    + _HOLDS_FN
    + """
if not holds(KEYS[1], ARGV[2]) then return 0 end
take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
          ARGV[6], ARGV[7], ARGV[8], ARGV[9], ARGV[10], {unpack(ARGV, 11)})
redis.call('HSET', KEYS[1], 'status', 'succeeded', 'result_file', ARGV[6],
  'finished_at', ARGV[3], 'percent', 100)
redis.call('HDEL', KEYS[1], 'queue_position', 'step')
redis.call('SREM', KEYS[7], ARGV[1])
redis.call('ZREM', KEYS[8], ARGV[1])
redis.call('PEXPIREAT', KEYS[1], ARGV[4])
if KEYS[11] then redis.call('SET', KEYS[11], ARGV[1], 'PXAT', ARGV[4]) end
emit(KEYS[1], KEYS[9], KEYS[10], ARGV[5],
     {'event', 'done', 'conversion_id', ARGV[1], 'status', 'succeeded', 'result_file', ARGV[6]})
return 1
"""
)

# Fail or cancel a conversion, unpin its source and let it expire: 1, or 0 when it may not.
# A worker needs the lease; without a worker ('', the API and the scheduler) any conversion
# that is not finished yet may be finished, a queued one is also taken off its pending list.
# Emits a ``done`` event carrying the status and the errors.
# KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
#       conv:{id}:events, session:{owner}:events
# ARGV: conv id, status, worker or '', errors (JSON), now, expires_at, session TTL (ms)
FINISH: Final = (
    EMIT_FN
    + _HOLDS_FN
    + """
if ARGV[3] == '' then
  local status = redis.call('HGET', KEYS[1], 'status')
  if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
elseif not holds(KEYS[1], ARGV[3]) then
  return 0
end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'errors', ARGV[4], 'finished_at', ARGV[5])
redis.call('HDEL', KEYS[1], 'queue_position')
redis.call('SREM', KEYS[2], ARGV[1])
redis.call('ZREM', KEYS[3], ARGV[1])
redis.call('LREM', KEYS[4], 0, ARGV[1])
redis.call('PEXPIREAT', KEYS[1], ARGV[6])
emit(KEYS[1], KEYS[5], KEYS[6], ARGV[7],
     {'event', 'done', 'conversion_id', ARGV[1], 'status', ARGV[2], 'errors', ARGV[4]})
return 1
"""
)

# Cancel a conversion for its owner. Queued (`not_started`): cancelled at once, its source
# unpinned and it taken off its pending list, as `FINISH` does; returns 'cancelled'. Running:
# `cancel` is set for its worker to stop it; returns 'requested'. Finished: nothing changes;
# returns its status ('' when the conversion is gone). Only the queued branch emits a ``done`` /
# ``cancelled`` event; a running one is reported by its worker when it stops.
# KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
#       conv:{id}:events, session:{owner}:events
# ARGV: conv id, now, expires_at, session TTL (ms)
CANCEL: Final = (
    EMIT_FN
    + """
local status = redis.call('HGET', KEYS[1], 'status')
if not status then return '' end
if status == 'in_progress' then
  redis.call('HSET', KEYS[1], 'cancel', 1)
  return 'requested'
end
if status ~= 'not_started' then return status end
redis.call('HSET', KEYS[1], 'status', 'cancelled', 'errors', '[]', 'finished_at', ARGV[2])
redis.call('HDEL', KEYS[1], 'queue_position')
redis.call('SREM', KEYS[2], ARGV[1])
redis.call('ZREM', KEYS[3], ARGV[1])
redis.call('LREM', KEYS[4], 0, ARGV[1])
redis.call('PEXPIREAT', KEYS[1], ARGV[3])
emit(KEYS[1], KEYS[5], KEYS[6], ARGV[4],
     {'event', 'done', 'conversion_id', ARGV[1], 'status', 'cancelled', 'errors', '[]'})
return 'cancelled'
"""
)

# Put a running conversion back at the front of its session's pending list, `attempts` kept,
# its progress cleared (`worker`, `percent`, `step`, `started_at`; the stage is ``queued``) and
# the session on the round-robin list if it is not there: 1, or 0 without the lease.
# Emits a ``progress`` / ``queued`` event.
# KEYS: conv:{id}, convs:running, pending:{queue}:{owner}, pending:{queue}:sessions,
#       conv:{id}:events, session:{owner}:events
# ARGV: conv id, worker or '', owner, session TTL (ms)
REQUEUE: Final = (
    EMIT_FN
    + _HOLDS_FN
    + JOIN_ROTATION_FN
    + """
if not holds(KEYS[1], ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], 'status', 'not_started', 'stage', 'queued')
redis.call('HDEL', KEYS[1], 'worker', 'percent', 'step', 'started_at')
redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('LPUSH', KEYS[3], ARGV[1])
join_rotation(KEYS[4], ARGV[3])
emit(KEYS[1], KEYS[5], KEYS[6], ARGV[4],
     {'event', 'progress', 'conversion_id', ARGV[1], 'stage', 'queued'})
return 1
"""
)

# Report progress of a running conversion: 1, or 0 when the worker no longer holds the lease
# (nothing changes, nothing is emitted). Emits a ``progress`` event.
# KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
# ARGV: conv id, worker, stage, step ('' for none), percent, session TTL (ms)
PROGRESS: Final = (
    EMIT_FN
    + _HOLDS_FN
    + """
if not holds(KEYS[1], ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], 'stage', ARGV[3], 'percent', ARGV[5])
local fields = {'event', 'progress', 'conversion_id', ARGV[1], 'stage', ARGV[3],
                'percent', ARGV[5]}
if ARGV[4] == '' then
  redis.call('HDEL', KEYS[1], 'step')
else
  redis.call('HSET', KEYS[1], 'step', ARGV[4])
  table.insert(fields, 'step')
  table.insert(fields, ARGV[4])
end
emit(KEYS[1], KEYS[2], KEYS[3], ARGV[6], fields)
return 1
"""
)

# Drop a convs:running entry whose conversion is not running (finished, requeued or gone):
# 1 dropped, 0 kept. Checked here, not by the caller, so a START in between keeps its entry.
# KEYS: conv:{id}, convs:running   ARGV: conv id
DROP_STALE_RUNNING: Final = """
if redis.call('HGET', KEYS[1], 'status') == 'in_progress' then return 0 end
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
"""

# Release a queue message a dead stream consumer held: ack it and, when its attempt never
# started (``not_started`` with ``attempts == attempt - 1``) and the conversion is not on its
# pending list, put it back at the front of that list (and the session in rotation), or nothing
# would ever run it again. 1 put back, 0 only acked.
# KEYS: queue:{queue}, conv:{id}, pending:{queue}:{owner}, pending:{queue}:sessions
# ARGV: consumer group, message id, conv id, attempt, owner
REPEND: Final = (
    JOIN_ROTATION_FN
    + """
local put_back = 0
local attempts = tonumber(redis.call('HGET', KEYS[2], 'attempts') or '0')
if redis.call('HGET', KEYS[2], 'status') == 'not_started'
    and attempts == tonumber(ARGV[4]) - 1
    and not redis.call('LPOS', KEYS[3], ARGV[3]) then
  redis.call('LPUSH', KEYS[3], ARGV[3])
  join_rotation(KEYS[4], ARGV[5])
  put_back = 1
end
redis.call('XACK', KEYS[1], ARGV[1], ARGV[2])
return put_back
"""
)

# After the scheduler kicked (or skipped) the head of a session's pending list: pop it, unless
# the head changed meanwhile (a retry went to the front), then move the session to the back of
# the round-robin list, or drop it from the list when it has nothing left. Peek, kick, then
# advance: a scheduler that dies before this kicks the same attempt again, which START skips.
# KEYS: pending:{queue}:sessions, pending:{queue}:{owner}   ARGV: owner, conv id ('' for none)
ADVANCE: Final = """
if ARGV[2] ~= '' and redis.call('LINDEX', KEYS[2], 0) == ARGV[2] then
  redis.call('LPOP', KEYS[2])
end
if redis.call('LLEN', KEYS[2]) == 0 then
  redis.call('LREM', KEYS[1], 0, ARGV[1])
elseif redis.call('LINDEX', KEYS[1], 0) == ARGV[1] then
  redis.call('LMOVE', KEYS[1], KEYS[1], 'LEFT', 'RIGHT')
end
return 1
"""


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
        file_owner: Whose indexes hold the file, for the key names. Defaults to `owner`; the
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
    ]
    return release_keys, [file_id, owner or "", str(now), sha256]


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
    from convertly_core.settings import settings

    return str(settings.session_ttl_seconds * 1000)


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
    conv: ConversionRecord, result: FileRecord, *, worker: str, now: int
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `SUCCEED`: `worker` stores `result` as `conv`'s result at `now`."""
    file_keys, file_argv = take_file_args(result)
    script_keys = [
        keys.conv(conv.id),
        *file_keys,
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        *event_keys(conv),
    ]
    if conv.reuse_key is not None:
        script_keys.append(keys.reuse(conv.owner, conv.reuse_key))
    argv = [conv.id, worker, str(now), str(conv.expires_at), session_ttl_ms(), *file_argv]
    return script_keys, argv


def finish_args(
    conv: ConversionRecord,
    status: ConversionStatus,
    *,
    worker: str | None,
    errors: list[StoredError],
    now: int,
) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `FINISH`.

    Args:
        conv: The conversion to finish.
        status: ``failed`` or ``cancelled``.
        worker: The worker that must hold the lease; None for the API and the scheduler.
        errors: Why it failed (stored as JSON).
        now: Epoch milliseconds, the ``finished_at``.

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
    ]
    argv = [
        conv.id,
        status,
        worker or "",
        json.dumps(errors),
        str(now),
        str(conv.expires_at),
        session_ttl_ms(),
    ]
    return script_keys, argv


def cancel_args(conv: ConversionRecord, *, now: int) -> tuple[list[str], list[str]]:
    """``(KEYS, ARGV)`` for `CANCEL`: cancel `conv` at `now` (epoch ms)."""
    script_keys = [
        keys.conv(conv.id),
        keys.file_pins(conv.source_file),
        keys.CONVS_RUNNING,
        keys.pending(conv.queue, conv.owner),
        *event_keys(conv),
    ]
    return script_keys, [conv.id, str(now), str(conv.expires_at), session_ttl_ms()]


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
