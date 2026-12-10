"""Storing uploads, looking files up for their owner and deleting them."""

import asyncio
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import (
    FileInUseHttpError,
    NotFoundHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.common.ids import new_id
from convertly_api.common.pagination import Cursor, walk_index
from convertly_api.files import repository
from convertly_core.formats import FORMATS, detect_format
from convertly_core.infra import keys
from convertly_core.infra.records import FileRecord, now_ms
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from redis.asyncio import Redis

    from convertly_api.files.schemas import FileListQuery
    from convertly_api.files.uploads import Upload
    from convertly_api.sessions.service import Session
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# The media type of a download whose format is unknown.
_OCTET_STREAM: Final = "application/octet-stream"


@dataclass(frozen=True, slots=True)
class Download:
    """What a download streams: the blob and how to present it."""

    path: Path
    media_type: str
    filename: str
    etag: str


async def in_storage[T](call: Callable[..., T], *args: object) -> T:
    """Run a blocking storage call in a thread.

    A missing file (`FileNotFoundError`) passes through for the caller to judge. Any other
    `OSError` (disk full, I/O error) is logged and answered with ``503``, never its text.
    """
    try:
        return await asyncio.to_thread(call, *args)
    except FileNotFoundError:
        raise
    except OSError:
        logger.exception("Storage call %s failed", getattr(call, "__name__", call))
        raise StorageUnavailableHttpError from None


async def store_upload(
    redis: Redis, storage: Storage, upload: Upload, *, owner: str
) -> tuple[FileRecord, bool]:
    """Detect the format, keep the blob and record the file.

    When the blob is already stored, the staged copy stays until the upload script has taken
    its reference: the scheduler may delete an orphan blob up to that moment, and
    `Storage.finish_save` then puts the copy back in place.
    When the upload script raised, it may have taken the reference all the same, so the copy
    is put in place then too (reconciliation removes a blob nothing references).

    Returns:
        The record and True, or this owner's existing file with the same content and False.
    """
    try:
        fmt = await in_storage(detect_format, upload.staged)
        await in_storage(storage.save_file, upload.staged, upload.sha256)
    except BaseException:
        await asyncio.to_thread(upload.staged.unlink, missing_ok=True)
        raise
    try:
        now = now_ms()
        stored = await repository.create_upload(
            redis,
            FileRecord(
                id=new_id(),
                owner=owner,
                name=upload.name,
                size=upload.size,
                format=fmt,
                sha256=upload.sha256,
                created_at=now,
                expires_at=now + settings.file_ttl_seconds * 1000,
                kind="upload",
            ),
        )
    except BaseException:
        # The original error wins: a failure of the copy-back is only logged.
        try:
            await asyncio.to_thread(storage.finish_save, upload.staged, upload.sha256)
        except OSError:
            logger.exception("Putting the staged upload back failed")
        raise
    await in_storage(storage.finish_save, upload.staged, upload.sha256)
    return stored


async def owned_file(redis: Redis, file_id: str, session: Session | None) -> FileRecord:
    """The session's unexpired file; ``404`` for anything else, another session's included."""
    if session is None:
        raise NotFoundHttpError("File")
    record = await repository.get_file(redis, file_id, owner=session.owner, now=now_ms())
    if record is None:
        raise NotFoundHttpError("File")
    return record


async def list_owned(
    redis: Redis, session: Session | None, query: FileListQuery
) -> tuple[list[FileRecord], Cursor | None]:
    """A page of the session's unexpired files (uploads and results) and the next page's cursor.

    Only ever this session's files. Without a session the list is empty. A query that picks
    files by ``id`` or ``sha256`` and finds none of them (first page) is ``404``, so another
    session's file looks exactly like a missing one.

    Raises:
        NotFoundHttpError: ``id`` or ``sha256`` matches none of the session's files.
    """
    after = None if query.start is None else Cursor.decode(query.start)
    records: list[FileRecord] = []
    following: Cursor | None = None
    if session is not None:
        now = now_ms()
        records, following = await walk_index(
            redis,
            keys.files_owner(session.owner),
            after=after,
            limit=query.limit,
            load=partial(repository.load_files, redis),
            # An expired file stays indexed until the scheduler's sweep releases it.
            keep=lambda record: not record.expired(now=now) and query.matches(record),
        )
    if not records and after is None and query.picks_files:
        raise NotFoundHttpError("File")
    return records, following


async def download(storage: Storage, record: FileRecord) -> Download:
    path = storage.path(record.sha256)
    try:
        # Stat here, not in `FileResponse`, so a storage failure is a 503, not a 500.
        await in_storage(path.stat)
    except FileNotFoundError:
        raise NotFoundHttpError("File") from None
    fmt = FORMATS.get(record.format)
    return Download(
        path=path,
        media_type=fmt.mime if fmt else _OCTET_STREAM,
        filename=record.name,
        etag=f'"{record.sha256}"',
    )


async def delete(redis: Redis, record: FileRecord) -> None:
    """Delete a file; ``409`` while a conversion still uses it."""
    match await repository.delete_file(redis, record, now=now_ms()):
        case -1:
            raise FileInUseHttpError
        case 0:
            raise NotFoundHttpError("File")
        case _:
            return
