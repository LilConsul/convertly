"""Redis key names shared by the API, the worker and the scheduler.

Plain strings only (no Redis import), so every service builds the same names. What each key
holds, who writes it and how long it lives is in ``docs/info/redis-keys.md``; change both
together. ``owner`` is always the hash of a session token, never the token.
"""

from typing import Final, Literal

FILES_EXPIRY: Final = "files:expiry"
BLOBS_ORPHAN: Final = "blobs:orphan"
WORKER_PATTERN: Final = "worker:*"
# Every blob:{sha256}; the scheduler's reconciliation scans them for leaked orphans.
BLOB_PATTERN: Final = "blob:*"
# Conversions in progress: member conv id, score started_at. The scheduler finds lost jobs here.
CONVS_RUNNING: Final = "convs:running"
# The holder id of the one running scheduler (a second copy waits for it to expire).
SCHEDULER_LOCK: Final = "scheduler:lock"


def session(owner: str) -> str:
    return f"session:{owner}"


def ratelimit(scope: Literal["ip", "session"], ident: str, bucket: str, window: int) -> str:
    """A request counter: `ident` is the IP (IPv6 as its /64) or the owner, `window` the epoch minute."""
    return f"ratelimit:{scope}:{ident}:{bucket}:{window}"


def file(file_id: str) -> str:
    return f"file:{file_id}"


def file_pins(file_id: str) -> str:
    """The conversions reading this file (their ids): it is kept while any is unfinished."""
    return f"file:{file_id}:pins"


def file_unpacking(file_id: str) -> str:
    """The zip batches still unpacking this zip (their ids): it is kept while any is listed."""
    return f"file:{file_id}:unpacking"


def files_owner(owner: str) -> str:
    return f"files:owner:{owner}"


def quota(owner: str) -> str:
    """The bytes a session's files take (field ``bytes``), for the storage quota."""
    return f"quota:{owner}"


def files_hash(owner: str, sha256: str) -> str:
    return f"files:hash:{owner}:{sha256}"


def blob(sha256: str) -> str:
    return f"blob:{sha256}"


def conv(conv_id: str) -> str:
    return f"conv:{conv_id}"


def conv_events(conv_id: str) -> str:
    return f"conv:{conv_id}:events"


def session_events(owner: str) -> str:
    return f"session:{owner}:events"


def convs_owner(owner: str) -> str:
    return f"convs:owner:{owner}"


def convs_active(owner: str) -> str:
    """A session's queued and running conversions (a SET of ids), for the active-conversions limit."""
    return f"convs:active:{owner}"


def reuse(owner: str, reuse_key: str) -> str:
    return f"reuse:{owner}:{reuse_key}"


def idem(owner: str, key: str) -> str:
    return f"idem:{owner}:{key}"


def pending(queue: str, owner: str) -> str:
    return f"pending:{queue}:{owner}"


def pending_sessions(queue: str) -> str:
    return f"pending:{queue}:sessions"


def queue_stream(queue: str) -> str:
    """The taskiq stream of `queue` (``fast`` or ``slow``): the scheduler writes, workers read."""
    return f"queue:{queue}"


QUEUE_FAST: Final = queue_stream("fast")
QUEUE_SLOW: Final = queue_stream("slow")


def worker(worker_id: str) -> str:
    return f"worker:{worker_id}"


# Batches not finished yet; the scheduler's batches job walks them every tick.
BATCHES_OPEN: Final = "batches:open"


def batch(batch_id: str) -> str:
    return f"batch:{batch_id}"


def batch_items(batch_id: str) -> str:
    """A batch's conversion ids, in request order (a LIST)."""
    return f"batch:{batch_id}:items"


def batch_held(batch_id: str) -> str:
    """A batch's items not released to the queue yet, in order (a LIST)."""
    return f"batch:{batch_id}:held"


def batch_events(batch_id: str) -> str:
    return f"batch:{batch_id}:events"


def batches_owner(owner: str) -> str:
    return f"batches:owner:{owner}"


def batches_open_owner(owner: str) -> str:
    """The owner's batches not finished yet (a SET); its size is capped by `max_open_batches`."""
    return f"batches:open:{owner}"


def metrics(name: str) -> str:
    """A metric's counters (a HASH, permanent); `convertly_core.infra.metrics` names them."""
    return f"metrics:{name}"
