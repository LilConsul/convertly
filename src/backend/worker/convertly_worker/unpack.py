"""Unpack a batch's uploaded zip: check it, stream each entry into storage as an ordinary upload.

The zip is checked by `convertly_core.engine.zip_input` (zip-slip, bombs, symlinks). Every usable
entry becomes ``file:{id}`` (kind ``upload``, name = the entry's path in the zip, ``batch`` set)
under an id derived from the batch and the entry's index (`entry_file_id`), taken with
`TAKE_UPLOAD`, which never charges an id twice: a redelivered task finds the files it already
took and carries on with the rest. A zip that cannot be unpacked ends the batch ``failed`` with
one core script (`END_UNPACK`) and the task returns normally, so the message is not redelivered.
"""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from convertly_core import ConvertlyError, InvalidInputError
from convertly_core.engine.zip_input import extract_entry, list_entries, open_zip
from convertly_core.formats.detection import detect_format
from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    FileRecord,
    RecordError,
    StoredError,
    UnpackError,
    now_ms,
)
from convertly_core.infra.scripts import (
    END_UNPACK,
    TAKE_UPLOAD,
    end_unpack_args,
    take_upload_args,
)
from convertly_core.infra.storage import sha256_file
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pathlib import Path
    from zipfile import ZipFile

    from redis.asyncio import Redis

    from convertly_core.engine.zip_input import ZipEntry, ZipListing
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Extraction:
    """What taking the zip's entries gave.

    Attributes:
        files: The entries taken as uploads (new or from an earlier delivery), in zip order.
        errors: The entries that could not become files (symlink, unknown format, over quota, ...).
        extracted: One past the highest index of an entry taken, so ``entry_file_id(batch, i)``
            for ``i < extracted`` finds every taken file (zip order has gaps: junk, folders).
    """

    files: list[FileRecord]
    errors: list[UnpackError]
    extracted: int


@dataclass(frozen=True, slots=True)
class Prepared:
    """A batch whose zip was checked and whose entries were taken, ready to become items."""

    batch: BatchRecord
    extraction: Extraction


@dataclass(frozen=True, slots=True)
class _Staged:
    size: int
    format: str
    sha256: str


async def load_batch(redis: Redis, batch_id: str) -> BatchRecord | None:
    """The batch, or None when it is gone or malformed."""
    fields = await redis.hgetall(keys.batch(batch_id))
    if not fields:
        return None
    try:
        return BatchRecord.from_hash(batch_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"Batch {batch_id} has a malformed record")
        return None


async def load_file(redis: Redis, file_id: str) -> FileRecord | None:
    """The file, or None when it is gone or malformed."""
    fields = await redis.hgetall(keys.file(file_id))
    if not fields:
        return None
    try:
        return FileRecord.from_hash(file_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"File {file_id} has a malformed record")
        return None


async def fail(redis: Redis, batch: BatchRecord, code: str, message: str) -> None:
    """End the unpacking `batch` ``failed`` with this error and release its zip pin."""
    error = StoredError(code=code, message=message)
    script_keys, argv = end_unpack_args(batch, BatchStatus.FAILED, error, now=now_ms())
    await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv)


async def prepare(redis: Redis, storage: Storage, batch_id: str) -> Prepared | None:
    """Load the batch, check its zip and take its entries as uploads.

    Returns None when there is nothing more to do: the batch is gone or past ``unpacking``
    (a redelivery, or a cancel), or the zip could not be unpacked, in which case the batch
    has been ended ``failed`` with the error. Anything else (a Redis or disk error) is raised.
    """
    batch = await load_batch(redis, batch_id)
    if batch is None or batch.status is not BatchStatus.UNPACKING or batch.source_archive is None:
        logger.info(f"Batch {batch_id} is not waiting to be unpacked; skipping")
        return None
    archive = await load_file(redis, batch.source_archive)
    if archive is None:
        await fail(redis, batch, InvalidInputError.code, "The uploaded zip is no longer available.")
        return None
    try:
        extraction = await _read_archive(redis, storage, batch, archive)
    except ConvertlyError as exc:
        logger.info(f"Batch {batch.id} cannot be unpacked: {exc.code}")
        await fail(redis, batch, exc.code, str(exc))
        return None
    return Prepared(batch, extraction)


async def _read_archive(
    redis: Redis, storage: Storage, batch: BatchRecord, archive: FileRecord
) -> Extraction:
    """List the zip's entries and take them; ConvertlyError for a zip that cannot be unpacked."""
    zf = await asyncio.to_thread(_open, storage.path(archive.sha256))
    try:
        listing = await asyncio.to_thread(
            list_entries,
            zf,
            targets=len(batch.targets),
            max_items=settings.max_batch_items,
            max_total=settings.zip_uncompressed_limit,
            max_ratio=settings.max_zip_ratio,
        )
        return await _take_entries(redis, storage, zf, batch, listing)
    finally:
        await asyncio.to_thread(zf.close)


def _open(path: Path) -> ZipFile:
    try:
        return open_zip(path)
    except FileNotFoundError:  # the blob was deleted: the zip expired
        raise InvalidInputError("The uploaded zip is no longer available.") from None


async def _take_entries(
    redis: Redis, storage: Storage, zf: ZipFile, batch: BatchRecord, listing: ZipListing
) -> Extraction:
    """Take every listed entry as an upload; the first one over the quota fails the rest too.

    Raises:
        ZipTooLargeError: An entry holds more bytes than it declared, or the zip's real size
            passes the limit. Entries already taken stay and expire.
        InvalidInputError: An entry's data cannot be read.
    """
    errors = [UnpackError(entry=p, code=c, message=m) for p, c, m in listing.skipped]
    files: list[FileRecord] = []
    extracted = 0
    over_quota = False
    used = 0
    for entry in listing.entries:
        budget = settings.zip_uncompressed_limit - used
        outcome = None
        if not over_quota:
            outcome = await _take_entry(redis, storage, zf, batch, entry, budget=budget)
        if outcome is None:
            over_quota = True
            message = f"{entry.path} does not fit in the storage quota"
            errors.append(
                UnpackError(entry=entry.path, code="storage_quota_exceeded", message=message)
            )
        elif isinstance(outcome, FileRecord):
            files.append(outcome)
            used += outcome.size
            extracted = entry.index + 1
        else:
            errors.append(outcome)
    return Extraction(files=files, errors=errors, extracted=extracted)


async def _take_entry(  # noqa: PLR0913 - the zip, the entry and where it goes
    redis: Redis, storage: Storage, zf: ZipFile, batch: BatchRecord, entry: ZipEntry, *, budget: int
) -> FileRecord | UnpackError | None:
    """Take one entry: its file, an error for the entry, or None when the quota is used up.

    A file of an earlier delivery is returned as it is, so nothing is extracted or charged twice.
    """
    file_id = entry_file_id(batch.id, entry.index)
    existing = await load_file(redis, file_id)
    if existing is not None:
        return existing
    staged = storage.temp_path(suffix=PurePosixPath(entry.path).suffix)
    found = await asyncio.to_thread(_stage, zf, entry, staged, budget)
    if found is None:
        message = f"Cannot tell what kind of file {entry.path} is"
        return UnpackError(entry=entry.path, code="unknown_format", message=message)
    now = now_ms()
    record = FileRecord(
        id=file_id,
        owner=batch.owner,
        name=entry.path,
        size=found.size,
        format=found.format,
        sha256=found.sha256,
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        kind="upload",
        batch=batch.id,
    )
    return await _store(redis, storage, record, staged)


def _stage(zf: ZipFile, entry: ZipEntry, staged: Path, budget: int) -> _Staged | None:
    """Extract the entry to `staged` and detect its format; None (staged removed) if unknown."""
    size = extract_entry(zf, entry, staged, budget=budget)
    try:
        fmt = detect_format(staged)
    except InvalidInputError:
        staged.unlink(missing_ok=True)
        return None
    return _Staged(size=size, format=fmt, sha256=sha256_file(staged))


async def _store(
    redis: Redis, storage: Storage, record: FileRecord, staged: Path
) -> FileRecord | None:
    """Save the blob and take the file's reference (`TAKE_UPLOAD`) as `tasks._succeed` does.

    Returns None when the file would take the session past its storage quota.
    """
    await asyncio.to_thread(storage.save_file, staged, record.sha256)
    script_keys, argv = take_upload_args(record, quota=settings.session_storage_quota)
    # A blob already stored kept `staged` until the reference is taken: the scheduler may have
    # deleted that orphan blob meanwhile, so put the bytes back when the script raised too.
    try:
        taken = await redis.eval(TAKE_UPLOAD, len(script_keys), *script_keys, *argv)
    except BaseException:
        await asyncio.to_thread(storage.finish_save, staged, record.sha256)
        raise
    if taken == 1:
        await asyncio.to_thread(storage.finish_save, staged, record.sha256)
    else:
        await asyncio.to_thread(staged.unlink, missing_ok=True)
    return None if taken == -1 else record
