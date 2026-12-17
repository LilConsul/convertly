"""Unpack a batch's uploaded zip: check it, stream each entry into storage as an ordinary upload.

The zip is checked by `convertly_core.engine.zip_input` (zip-slip, bombs, symlinks). Every usable
entry becomes ``file:{id}`` (kind ``upload``, name = the entry's path in the zip, ``batch`` set)
under an id derived from the batch and the entry's index (`entry_file_id`), taken with
`TAKE_UPLOAD`, which never charges an id twice: a redelivered task finds the files it already
took and carries on with the rest. A zip that cannot be unpacked ends the batch ``failed`` with
one core script (`END_UNPACK`) and the task returns normally, so the message is not redelivered.

The files are then planned exactly like a file batch's pairs (`plan_pairs`, then
`plan_batch_items`: skipped pairs in `skipped`, pairs no worker can run in `failed`) and
`CREATE_BATCH` stores the held items and the batch's ``in_progress`` status at once, only while
the batch is still ``unpacking``: a batch cancelled meanwhile gets nothing and the files taken
are released.
"""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from pydantic import ValidationError

from convertly_core import (
    ConvertlyError,
    InvalidInputError,
    InvalidOptionsError,
    MissingToolError,
    UnsupportedConversionError,
)
from convertly_core.engine.batch import plan_pairs
from convertly_core.engine.jobs import UnpackJob
from convertly_core.engine.zip_input import extract_entry, list_entries, open_zip
from convertly_core.formats.detection import detect_format
from convertly_core.infra import keys
from convertly_core.infra.items import (
    BatchItems,
    entry_file_id,
    plan_batch_items,
    worker_converters,
)
from convertly_core.infra.logs import request_id
from convertly_core.infra.names import sanitize_entry_path
from convertly_core.infra.reads import load_batch, load_file
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    FileRecord,
    StoredError,
    UnpackError,
    now_ms,
)
from convertly_core.infra.scripts import (
    CREATE_BATCH,
    TAKE_UPLOAD,
    CreateBatchOutcome,
    TakeUploadOutcome,
    create_batch_args,
    take_upload_args,
)
from convertly_core.infra.storage import sha256_file
from convertly_core.infra.store import end_unpacking, release_extracted
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pathlib import Path
    from zipfile import ZipFile

    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_core.engine.zip_input import ZipEntry, ZipListing
    from convertly_core.infra.items import Capabilities
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# The error of an entry that does not fit in the storage quota (the API's code for an upload).
QUOTA_EXCEEDED: Final = "storage_quota_exceeded"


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


class _Stopped(Exception):  # noqa: N818 - a signal, not an error
    """The batch stopped unpacking (cancelled, timed out) while its entries were taken."""


async def fail(redis: Redis, batch: BatchRecord, code: str, message: str) -> None:
    """End the unpacking `batch` ``failed`` with this error, releasing every file taken for it.

    A batch cancelled or failed meanwhile keeps its status and has its files released too
    (`end_unpacking`); one that went on (``in_progress``) keeps them for its items.
    """
    error = StoredError(code=code, message=message)
    await end_unpacking(redis, batch, BatchStatus.FAILED, error, now=now_ms())


async def prepare(redis: Redis, storage: Storage, batch_id: str) -> Prepared | None:
    """Load the batch, check its zip and take its entries as uploads.

    Returns None when there is nothing more to do: the batch is gone or past ``unpacking`` (a
    redelivery, or a cancel, also one that came while the entries were taken: what was taken is
    released), or the zip could not be unpacked, in which case the batch has been ended
    ``failed`` with the error. Anything else (a Redis or disk error) is raised.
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
    except _Stopped:
        logger.info(f"Batch {batch.id} stopped unpacking; releasing its files")
        await release_extracted(redis, batch.id, now=now_ms())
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
    """Take every listed entry as an upload; the first one over the quota fails the rest.

    A file of an earlier delivery is reused whatever the quota says: it is charged already.

    Raises:
        ZipTooLargeError: An entry holds more bytes than it declared, or the zip's real size
            passes the limit. The entries already taken are released when the batch fails.
        InvalidInputError: An entry's data cannot be read.
        _Stopped: The batch stopped unpacking; nothing more is taken.
    """
    files: list[FileRecord] = []
    errors = [UnpackError(entry=p, code=c, message=m) for p, c, m in listing.skipped]
    extracted = 0
    over_quota = False
    used = 0
    for entry in listing.entries:
        budget = settings.zip_uncompressed_limit - used
        outcome = await load_file(redis, entry_file_id(batch.id, entry.index))
        if outcome is None and not over_quota:
            outcome = await _take_entry(redis, storage, zf, batch, entry, budget=budget)
        if outcome is None:
            over_quota = True
            message = f"{entry.path} does not fit in the storage quota"
            errors.append(UnpackError(entry=entry.path, code=QUOTA_EXCEEDED, message=message))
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
    """Take one entry: its file, an error for the entry, or None when the quota is used up."""
    file_id = entry_file_id(batch.id, entry.index)
    staged = storage.temp_path(suffix=PurePosixPath(entry.path).suffix)
    found = await asyncio.to_thread(_stage, zf, entry, staged, budget)
    if found is None:
        message = f"Cannot tell what kind of file {entry.path} is"
        return UnpackError(entry=entry.path, code="unknown_format", message=message)
    now = now_ms()
    record = FileRecord(
        id=file_id,
        owner=batch.owner,
        name=sanitize_entry_path(entry.path),
        size=found.size,
        format=found.format,
        sha256=found.sha256,
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        kind="upload",
        batch=batch.id,
    )
    return await _store(redis, storage, record, staged, index=entry.index)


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
    redis: Redis, storage: Storage, record: FileRecord, staged: Path, *, index: int
) -> FileRecord | None:
    """Save the blob and take the file's reference (`TAKE_UPLOAD`) as `tasks._succeed` does.

    Returns None when the file would take the session past its storage quota.

    Raises:
        _Stopped: The batch no longer unpacks, so the file was not taken.
    """
    await asyncio.to_thread(storage.save_file, staged, record.sha256)
    script_keys, argv = take_upload_args(record, index=index, quota=settings.session_storage_quota)
    # A blob already stored kept `staged` until the reference is taken: the scheduler may have
    # deleted that orphan blob meanwhile, so put the bytes back when the script raised too.
    try:
        outcome = TakeUploadOutcome(
            int(await redis.eval(TAKE_UPLOAD, len(script_keys), *script_keys, *argv))
        )
    except BaseException:
        await asyncio.to_thread(storage.finish_save, staged, record.sha256)
        raise
    if outcome is TakeUploadOutcome.TAKEN:
        await asyncio.to_thread(storage.finish_save, staged, record.sha256)
    else:
        await asyncio.to_thread(staged.unlink, missing_ok=True)
    match outcome:
        case TakeUploadOutcome.NOT_UNPACKING:
            raise _Stopped
        case TakeUploadOutcome.OVER_QUOTA:
            return None
        case _:
            return record


async def plan(  # noqa: PLR0913 - keyword-only: the context of the plan
    redis: Redis,
    batch: BatchRecord,
    files: list[FileRecord],
    capable: Capabilities,
    *,
    now: int,
    trace: str | None,
) -> BatchItems:
    """Plan every (file, target) pair as a file batch's: `plan_pairs`, then `plan_batch_items`.

    An earlier result is reused; a same-format or unsupported pair is skipped and a pair no
    worker can run fails on its own, as in a file batch. `trace` is the request id the items
    carry.

    Raises:
        InvalidOptionsError: An option no converter has, or a value every one rejects.
        UnsupportedConversionError: A target is not a known format.
    """
    pairs = [(source, target) for source in files for target in batch.targets]
    plans = plan_pairs([(source.format, target) for source, target in pairs], batch.options)
    return await plan_batch_items(
        redis,
        [(source, fitted) for (source, _), fitted in zip(pairs, plans, strict=True)],
        owner=batch.owner,
        now=now,
        capable=capable,
        request_id=trace,
        batch=batch.id,
    )


async def unpack(payload: dict[str, JsonValue], *, redis: Redis, storage: Storage) -> None:
    """Unpack the zip of the batch `payload` names (an `UnpackJob` as JSON) into held items.

    Always returns normally, because the worker acknowledges a task whether it raised or not
    (`WHEN_EXECUTED`), so nothing is redelivered. A message it cannot use, a batch that no
    longer unpacks (a redelivery, a cancel) and a zip that cannot be unpacked (the batch ends
    ``failed``) are expected. An unexpected error (disk full, Redis down, a bug) is logged, and
    the batch is ended ``failed`` / ``internal_error`` with the files taken so far released, as
    far as Redis still answers; if it does not, the scheduler's unpacking timeout ends the batch.
    """
    try:
        job = UnpackJob.model_validate(payload)
    except ValidationError:
        logger.exception("Dropping a malformed unpack message")
        return
    token = request_id.set(job.request_id)
    try:
        await _unpack(job, redis, storage)
    except Exception:  # a process boundary: the task is not redelivered, so end the batch
        logger.exception(f"Unpacking batch {job.batch_id} failed unexpectedly")
        await _abort(redis, job.batch_id)
    finally:
        request_id.reset(token)


async def _abort(redis: Redis, batch_id: str) -> None:
    """Best effort after an unexpected error: end the batch and release what was taken."""
    try:
        batch = await load_batch(redis, batch_id)
        if batch is None or batch.source_archive is None:
            return
        message = "The zip could not be unpacked because of an internal error."
        await fail(redis, batch, "internal_error", message)
    except Exception:  # noqa: BLE001 - nothing more can be done; the scheduler's timeout ends it
        logger.warning(f"Could not end batch {batch_id} after an error; leaving it to the timeout")


async def _unpack(job: UnpackJob, redis: Redis, storage: Storage) -> None:
    prepared = await prepare(redis, storage, job.batch_id)
    if prepared is None:
        return
    batch, extraction = prepared.batch, prepared.extraction
    now = now_ms()
    capable = await worker_converters(redis)
    try:
        planned = await plan(redis, batch, extraction.files, capable, now=now, trace=job.request_id)
    except (InvalidOptionsError, UnsupportedConversionError) as exc:  # `as` needs parentheses
        await fail(redis, batch, exc.code, str(exc))
        return
    if not planned.order:
        await fail(redis, batch, *_nothing_to_run(extraction, planned))
        return
    await _create(redis, batch, extraction, planned, now=now)


def _nothing_to_run(extraction: Extraction, planned: BatchItems) -> tuple[str, str]:
    """Why a zip none of whose pairs can run fails, as a file batch's submit is refused.

    No worker for any pair is ``missing_tool``; no file at all because none fitted in the
    storage quota is ``storage_quota_exceeded``; anything else is ``unsupported``.
    """
    if planned.failed:
        return MissingToolError.code, "No worker can run any conversion of this zip right now."
    if not extraction.files and any(e["code"] == QUOTA_EXCEEDED for e in extraction.errors):
        return QUOTA_EXCEEDED, "No file of this zip fits in the storage quota."
    return UnsupportedConversionError.code, "Nothing in this zip can be converted."


async def _create(
    redis: Redis, batch: BatchRecord, extraction: Extraction, planned: BatchItems, *, now: int
) -> None:
    """Store the items and set the batch ``in_progress``, unless it stopped unpacking meanwhile.

    The batch was counted among its owner's open batches when the API stored it, so no limit is
    checked again. Its held items wait for a slot from now (`released_at`), not from the submit.
    """
    stored = batch.model_copy(
        update={
            "status": BatchStatus.IN_PROGRESS,
            "skipped": planned.skipped,
            "failed": planned.failed,
            "unpack_errors": extraction.errors,
            "extracted": extraction.extracted,
            "released_at": now,
        }
    )
    active = sorted(str(member) for member in await redis.smembers(keys.convs_active(batch.owner)))
    script_keys, argv = create_batch_args(
        stored,
        planned.new,
        planned.order,
        active_members=active,
        open_batches=[],
        now=now,
        active_limit=settings.max_active_conversions,
        open_limit=None,
        expect=BatchStatus.UNPACKING,
    )
    match CreateBatchOutcome(
        int(await redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv))
    ):
        case CreateBatchOutcome.CREATED:
            logger.info(f"Batch {batch.id} unpacked into {len(planned.new)} items")
        case CreateBatchOutcome.NOT_UNPACKING:
            # Another delivery may have won the batch (now in_progress): its items list the files.
            # One ended meanwhile was released by whoever ended it; releasing again is harmless.
            current = await load_batch(redis, batch.id)
            if current is not None and current.status is not BatchStatus.IN_PROGRESS:
                logger.info(f"Batch {batch.id} was ended while it unpacked; releasing its files")
                await release_extracted(redis, batch.id, now=now_ms())
        case _:  # SOURCE_GONE: a file taken from the zip is gone
            message = "A file of the zip is gone."
            await fail(redis, batch, InvalidInputError.code, message)
