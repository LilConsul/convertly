"""Storing uploads, looking files up for their owner and deleting them."""

import asyncio
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import (
    FileInUseHttpError,
    NotFoundHttpError,
    StorageQuotaExceededHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.common.ids import new_id
from convertly_api.common.pagination import Cursor, PageStart, Window, walk_index, window_of
from convertly_api.files import repository
from convertly_core.formats import FORMATS, detect_format
from convertly_core.infra import keys
from convertly_core.infra.functions.files import ReleaseOutcome
from convertly_core.infra.names import sanitize_filename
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


async def storage_used(redis: Redis, owner: str) -> int:
    """The bytes the owner's files take now, for the storage quota check before an upload."""
    return await repository.storage_used(redis, owner)


async def store_upload(
    redis: Redis, storage: Storage, upload: Upload, *, owner: str
) -> tuple[FileRecord, bool]:
    """Detect the format, keep the blob and record the file.

    When the blob is already stored, the staged copy stays until the upload function has taken
    its reference: the scheduler may delete an orphan blob up to that moment, and
    `Storage.finish_save` then puts the copy back in place.
    When the upload function raised, it may have taken the reference all the same, so the copy
    is put in place then too (reconciliation removes a blob nothing references).

    Returns:
        The record and True, or this owner's existing file with the same content and False.

    Raises:
        StorageQuotaExceededHttpError: ``413``, the new file does not fit in the session's
            storage quota; the staged copy is removed and nothing is recorded (a blob no
            file references waits on ``blobs:orphan`` for the cleanup).
    """
    try:
        fmt = await in_storage(detect_format, upload.staged)
        await in_storage(storage.save_file, upload.staged, upload.sha256)
    except BaseException:
        await asyncio.to_thread(upload.staged.unlink, missing_ok=True)
        raise
    try:
        stored = await _record_upload(redis, upload, fmt=fmt, owner=owner)
    except BaseException:
        # The original error wins: a failure of the copy-back is only logged.
        try:
            await asyncio.to_thread(storage.finish_save, upload.staged, upload.sha256)
        except OSError:
            logger.exception("Putting the staged upload back failed")
        raise
    await in_storage(storage.finish_save, upload.staged, upload.sha256)
    return stored


async def _record_upload(
    redis: Redis, upload: Upload, *, fmt: str, owner: str
) -> tuple[FileRecord, bool]:
    """Record the upload (or find the same content); ``413`` when it does not fit in the quota."""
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
    if stored is None:
        raise StorageQuotaExceededHttpError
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
) -> Window[FileRecord]:
    """A page of the session's unexpired files (uploads and results) and where its neighbours start.

    Only ever this session's files. Without a session the list is empty. A query that picks
    files by ``id`` or ``sha256`` and finds none of them is ``404`` on any page, so another
    session's file looks exactly like a missing one.

    ``id`` loads the named files directly; ``sha256`` walks the session's index, because
    ``files:hash`` knows only uploads, not results.

    Raises:
        NotFoundHttpError: ``id`` or ``sha256`` matches none of the session's files.
    """
    start = None if query.start is None else PageStart.decode(query.start)
    if session is None:
        if query.picks_files:
            raise NotFoundHttpError("File")
        return Window(items=[], next=None, prev=None)
    now = now_ms()

    def keep(record: FileRecord) -> bool:
        # An expired file stays indexed until the scheduler's sweep releases it.
        return (
            record.owner == session.owner and not record.expired(now=now) and query.matches(record)
        )

    if query.id is not None:
        return await _picked_by_id(redis, query.id, start=start, limit=query.limit, keep=keep)
    walk = partial(
        walk_index,
        redis,
        keys.files_owner(session.owner),
        load=partial(repository.load_files, redis),
        keep=keep,
    )
    window = await walk(start=start, limit=query.limit)
    if (
        not window.items
        and query.picks_files
        and (start is None or not (await walk(start=None, limit=1)).items)
    ):
        raise NotFoundHttpError("File")
    return window


async def _picked_by_id(
    redis: Redis,
    file_ids: list[str],
    *,
    start: PageStart | None,
    limit: int,
    keep: Callable[[FileRecord], bool],
) -> Window[FileRecord]:
    """A page of the files named by `file_ids` that `keep` accepts; ``404`` when none is."""
    loaded = await repository.load_files(redis, list(dict.fromkeys(file_ids)))
    kept = sorted(
        (
            (Cursor(score=record.created_at, id=record.id), record)
            for record in loaded
            if record is not None and keep(record)
        ),
        key=lambda entry: (entry[0].score, entry[0].id),
        reverse=True,
    )
    if not kept:
        raise NotFoundHttpError("File")
    return window_of(kept, start=start, limit=limit)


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
        # A zip entry's name keeps its folders (`photos/a.png`); the download names the file only.
        filename=sanitize_filename(record.name),
        etag=f'"{record.sha256}"',
    )


async def delete(redis: Redis, record: FileRecord) -> None:
    """Delete a file; ``409`` while a conversion still uses it."""
    match await repository.delete_file(redis, record, now=now_ms()):
        case ReleaseOutcome.PINNED:
            raise FileInUseHttpError
        case ReleaseOutcome.GONE:
            raise NotFoundHttpError("File")
        case ReleaseOutcome.RELEASED:
            return
