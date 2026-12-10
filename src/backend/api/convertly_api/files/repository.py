"""File records in Redis: ``file:{id}`` and the indexes that point to it.

Key names come from `convertly_core.infra.keys` and the hash encoding from `convertly_core.infra.records`,
shared with the worker. Multi-key changes are Lua scripts, so Redis applies them atomically.
"""

from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import StorageQuotaExceededHttpError
from convertly_core.infra import keys
from convertly_core.infra.records import FileRecord, RecordError
from convertly_core.infra.scripts import (
    RELEASE_FILE,
    TAKE_FILE_FN,
    load_lua,
    release_file_args,
    take_file_args,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Create an upload record unless this session already has the same content.
_CREATE_UPLOAD: Final = TAKE_FILE_FN + load_lua("convertly_api.files", "create_upload.lua")


async def create_upload(redis: Redis, record: FileRecord) -> tuple[FileRecord, bool]:
    """Store `record`, or find this owner's unexpired file with the same content.

    A new file must fit in the owner's storage quota; a file found by content adds nothing.

    Returns:
        The stored record and True, or the existing one and False.

    Raises:
        StorageQuotaExceededHttpError: ``413``, the new file would take the session past
            `settings.session_storage_quota`; nothing is stored.
    """
    file_keys, argv = take_file_args(record)
    file_id = await redis.eval(
        _CREATE_UPLOAD,
        len(file_keys) + 1,
        keys.files_hash(record.owner, record.sha256),
        *file_keys,
        str(settings.session_storage_quota),
        *argv,
    )
    if file_id == -1:
        raise StorageQuotaExceededHttpError
    if file_id == record.id:
        return record, True
    existing = await get_file(redis, str(file_id), owner=record.owner, now=record.created_at)
    if existing is None:  # expired between the two calls: store this one instead
        raise RecordError(f"File {file_id} vanished during upload")
    return existing, False


async def storage_used(redis: Redis, owner: str) -> int:
    """The bytes the owner's files take now, counted against the storage quota."""
    return int(await redis.hget(keys.quota(owner), "bytes") or 0)


async def get_file(redis: Redis, file_id: str, *, owner: str, now: int) -> FileRecord | None:
    """The owner's unexpired file, or None (also for another session's file)."""
    fields = await redis.hgetall(keys.file(file_id))
    if not fields:
        return None
    record = FileRecord.from_hash(file_id, {str(k): str(v) for k, v in fields.items()})
    if record.owner != owner or record.expired(now=now):
        return None
    return record


async def load_files(redis: Redis, file_ids: list[str]) -> list[FileRecord | None]:
    """The files with these ids, in order; None for one whose hash is gone."""
    async with redis.pipeline(transaction=False) as pipe:
        for file_id in file_ids:
            pipe.hgetall(keys.file(file_id))
        rows = await pipe.execute()
    return [
        FileRecord.from_hash(file_id, {str(k): str(v) for k, v in row.items()}) if row else None
        for file_id, row in zip(file_ids, rows, strict=True)
    ]


async def delete_file(redis: Redis, record: FileRecord, *, now: int) -> int:
    """Delete `record`: 1 deleted, 0 already gone, -1 pinned by a conversion."""
    release_keys, argv = release_file_args(
        record.id, owner=record.owner, sha256=record.sha256, now=now
    )
    return int(await redis.eval(RELEASE_FILE, len(release_keys), *release_keys, *argv))
