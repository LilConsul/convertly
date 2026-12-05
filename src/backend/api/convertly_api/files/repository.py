"""File records in Redis: ``file:{id}`` and the indexes that point to it.

Key names come from `convertly_core.infra.keys` and the hash encoding from `convertly_core.infra.records`,
shared with the worker. Multi-key changes are Lua scripts, so Redis applies them atomically.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import FileRecord, RecordError

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Create an upload record unless this session already has the same content.
# files:hash expires with the file it points to, so a hit is always an unexpired file.
# KEYS: files:hash, file:{id}, files:owner, blob, files:expiry, blobs:orphan
# ARGV: id, created_at, expires_at, sha256, size, then the file hash's field/value pairs.
_CREATE_UPLOAD: Final = """
local existing = redis.call('GET', KEYS[1])
if existing then return existing end
redis.call('HSET', KEYS[2], unpack(ARGV, 6))
redis.call('ZADD', KEYS[3], ARGV[2], ARGV[1])
redis.call('SET', KEYS[1], ARGV[1], 'PXAT', ARGV[3])
redis.call('HINCRBY', KEYS[4], 'refs', 1)
redis.call('HSETNX', KEYS[4], 'size', ARGV[5])
redis.call('HSETNX', KEYS[4], 'created_at', ARGV[2])
redis.call('ZADD', KEYS[5], ARGV[3], ARGV[1])
redis.call('ZREM', KEYS[6], ARGV[4])
return ARGV[1]
"""

# Delete a file record unless it is pinned: 1 deleted, 0 gone or not the owner's, -1 pinned.
# The blob's reference count drops; at 0 the blob waits in blobs:orphan for the cleanup job.
# KEYS: file:{id}, file:{id}:pins, files:expiry, files:owner, files:hash, blob, blobs:orphan
# ARGV: id, owner, now, sha256
_DELETE_FILE: Final = """
if redis.call('HGET', KEYS[1], 'owner') ~= ARGV[2] then return 0 end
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


def _flatten(fields: dict[str, str]) -> list[str]:
    return [item for pair in fields.items() for item in pair]


async def create_upload(redis: Redis, record: FileRecord) -> tuple[FileRecord, bool]:
    """Store `record`, or find this owner's unexpired file with the same content.

    Returns:
        The stored record and True, or the existing one and False.
    """
    file_id = await redis.eval(
        _CREATE_UPLOAD,
        6,
        keys.files_hash(record.owner, record.sha256),
        keys.file(record.id),
        keys.files_owner(record.owner),
        keys.blob(record.sha256),
        keys.FILES_EXPIRY,
        keys.BLOBS_ORPHAN,
        record.id,
        str(record.created_at),
        str(record.expires_at),
        record.sha256,
        str(record.size),
        *_flatten(record.to_hash()),
    )
    if file_id == record.id:
        return record, True
    existing = await get_file(redis, str(file_id), owner=record.owner, now=record.created_at)
    if existing is None:  # expired between the two calls: store this one instead
        raise RecordError(f"File {file_id} vanished during upload")
    return existing, False


async def get_file(redis: Redis, file_id: str, *, owner: str, now: int) -> FileRecord | None:
    """The owner's unexpired file, or None (also for another session's file)."""
    fields = await redis.hgetall(keys.file(file_id))
    if not fields:
        return None
    record = FileRecord.from_hash(file_id, {str(k): str(v) for k, v in fields.items()})
    if record.owner != owner or record.expired(now=now):
        return None
    return record


async def delete_file(redis: Redis, record: FileRecord, *, now: int) -> int:
    """Delete `record`: 1 deleted, 0 already gone, -1 pinned by a conversion."""
    result = await redis.eval(
        _DELETE_FILE,
        7,
        keys.file(record.id),
        keys.file_pins(record.id),
        keys.FILES_EXPIRY,
        keys.files_owner(record.owner),
        keys.files_hash(record.owner, record.sha256),
        keys.blob(record.sha256),
        keys.BLOBS_ORPHAN,
        record.id,
        record.owner,
        str(now),
        record.sha256,
    )
    return int(result)
