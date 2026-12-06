"""Lua scripts the API, the worker and the scheduler share, and the helpers that build their arguments.

A file reference is taken and released in one place each (`TAKE_FILE`, `RELEASE_FILE`), so every
service keeps ``file:{id}``, its index entries and ``blob:{sha256}.refs`` consistent. Scripts that
need more (the API's upload dedupe, the worker's result) embed `TAKE_FILE_FN` in their own script,
so Redis still applies each as one atomic ``EVAL``. Every key a script touches is passed in ``KEYS``.
Pure strings and lists: no Redis import. What the keys hold is in ``docs/info/redis-keys.md``.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys

if TYPE_CHECKING:
    from convertly_core.infra.records import FileRecord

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
