"""Unpack a batch's uploaded zip: check it, stream each entry into storage as an ordinary upload.

The zip is checked by `convertly_core.engine.zip_input` (zip-slip, bombs, symlinks). Every usable
entry becomes ``file:{id}`` (kind ``upload``, name = the entry's path in the zip, ``batch`` set)
under an id derived from the batch and the entry's index (`entry_file_id`), taken with
`TAKE_UPLOAD`, which never charges an id twice: a redelivered task finds the files it already
took and carries on with the rest. A zip that cannot be unpacked ends the batch ``failed`` with
one core script (`END_UNPACK`) and the task returns normally, so the message is not redelivered.

The files are then planned like a file batch's pairs (`plan_pairs`) and `CREATE_BATCH` stores the
held items and the batch's ``in_progress`` status at once, only while the batch is still
``unpacking``: a batch cancelled meanwhile gets nothing and the files taken are released.
"""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from pydantic import ValidationError

from convertly_core import (
    ConvertlyError,
    InvalidInputError,
    InvalidOptionsError,
    UnsupportedConversionError,
)
from convertly_core.engine.batch import Failed, Skipped, plan_pairs
from convertly_core.engine.conversion import validate_conversion
from convertly_core.engine.jobs import UnpackJob
from convertly_core.engine.zip_input import extract_entry, list_entries, open_zip
from convertly_core.errors import ErrorCode
from convertly_core.formats.detection import detect_format
from convertly_core.infra import keys
from convertly_core.infra.items import build_item, entry_file_id, worker_converters
from convertly_core.infra.logs import request_id
from convertly_core.infra.names import sanitize_entry_path
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    FileRecord,
    RecordError,
    SkippedPair,
    StoredError,
    UnpackError,
    now_ms,
)
from convertly_core.infra.scripts import (
    CREATE_BATCH,
    END_UNPACK,
    RELEASE_FILE,
    TAKE_UPLOAD,
    CreateBatchOutcome,
    create_batch_args,
    end_unpack_args,
    release_file_args,
    take_upload_args,
)
from convertly_core.infra.storage import sha256_file
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pathlib import Path
    from zipfile import ZipFile

    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_core.engine.batch import PairPlan
    from convertly_core.engine.zip_input import ZipEntry, ZipListing
    from convertly_core.infra.items import Capabilities
    from convertly_core.infra.records import ConversionRecord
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


async def fail(redis: Redis, batch: BatchRecord, code: str, message: str) -> bool:
    """End the unpacking `batch` ``failed`` with this error and release its zip pin.

    Returns False when the batch no longer unpacks (it was cancelled meanwhile).
    """
    error = StoredError(code=code, message=message)
    script_keys, argv = end_unpack_args(batch, BatchStatus.FAILED, error, now=now_ms())
    return bool(await redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv))


async def fail_and_release(
    redis: Redis, batch: BatchRecord, files: list[FileRecord], code: str, message: str
) -> None:
    """`fail` the batch, then release the files taken for it, so their quota is given back.

    The files are released when the batch ended here, or was cancelled or failed meanwhile; a
    batch that went on (``in_progress``) may use them.
    """
    if not await fail(redis, batch, code, message):
        current = await load_batch(redis, batch.id)
        if current is None or current.status not in {BatchStatus.CANCELLED, BatchStatus.FAILED}:
            return
    await _release(redis, batch, files)


async def prepare(
    redis: Redis, storage: Storage, batch_id: str, *, taken: list[FileRecord]
) -> Prepared | None:
    """Load the batch, check its zip and take its entries as uploads.

    Every file taken is appended to `taken` as it happens, so the caller still knows them when
    an error interrupts the taking. Returns None when there is nothing more to do: the batch is
    gone or past ``unpacking`` (a redelivery, or a cancel), or the zip could not be unpacked, in
    which case the batch has been ended ``failed`` with the error. Anything else (a Redis or
    disk error) is raised.
    """
    batch = await load_batch(redis, batch_id)
    if batch is None or batch.status is not BatchStatus.UNPACKING or batch.source_archive is None:
        logger.info(f"Batch {batch_id} is not waiting to be unpacked; skipping")
        return None
    archive = await load_file(redis, batch.source_archive)
    if archive is None:
        await fail(
            redis, batch, ErrorCode.INVALID_INPUT, "The uploaded zip is no longer available."
        )
        return None
    try:
        extraction = await _read_archive(redis, storage, batch, archive, taken)
    except ConvertlyError as exc:
        logger.info(f"Batch {batch.id} cannot be unpacked: {exc.code}")
        await fail_and_release(redis, batch, taken, exc.code, str(exc))
        return None
    return Prepared(batch, extraction)


async def _read_archive(
    redis: Redis, storage: Storage, batch: BatchRecord, archive: FileRecord, taken: list[FileRecord]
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
        return await _take_entries(redis, storage, zf, batch, listing, files=taken)
    finally:
        await asyncio.to_thread(zf.close)


def _open(path: Path) -> ZipFile:
    try:
        return open_zip(path)
    except FileNotFoundError:  # the blob was deleted: the zip expired
        raise InvalidInputError("The uploaded zip is no longer available.") from None


async def _take_entries(  # noqa: PLR0913 - the zip, its listing and where the files are kept
    redis: Redis,
    storage: Storage,
    zf: ZipFile,
    batch: BatchRecord,
    listing: ZipListing,
    *,
    files: list[FileRecord],
) -> Extraction:
    """Take every listed entry as an upload (into `files`); the first one over the quota fails the rest.

    A file of an earlier delivery is reused whatever the quota says: it is charged already.

    Raises:
        ZipTooLargeError: An entry holds more bytes than it declared, or the zip's real size
            passes the limit. Entries already taken stay and expire.
        InvalidInputError: An entry's data cannot be read.
    """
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
            errors.append(
                UnpackError(
                    entry=entry.path, code=ErrorCode.STORAGE_QUOTA_EXCEEDED, message=message
                )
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


@dataclass(frozen=True, slots=True)
class Plan:
    """The items to create for the taken files, and the pairs and entries left out."""

    items: list[ConversionRecord]
    skipped: list[SkippedPair]
    errors: list[UnpackError]


def plan_items(
    batch: BatchRecord,
    files: list[FileRecord],
    capable: Capabilities,
    *,
    now: int,
    trace: str | None,
) -> Plan:
    """Plan every (file, target) pair by the file batches' rules and build the items.

    A same-format or unsupported pair goes to `Plan.skipped`; a pair that fails, or has no
    worker to run it, goes to `Plan.errors` with its entry and target. `trace` is the request
    id the items carry.

    Raises:
        InvalidOptionsError: An option no converter has, or a value every one rejects.
        UnsupportedConversionError: A target is not a known format.
    """
    pairs = [(source, target) for source in files for target in batch.targets]
    plans = plan_pairs([(s.format, t) for s, t in pairs], batch.options, check_requirements=False)
    planned = Plan(items=[], skipped=[], errors=[])
    for (source, _), plan in zip(pairs, plans, strict=True):
        match plan.outcome:
            case Skipped(code=code, message=message):
                planned.skipped.append(
                    SkippedPair(file_id=source.id, target=plan.target, code=code, message=message)
                )
            case Failed(code=code, message=message):
                planned.errors.append(
                    UnpackError(entry=source.name, target=plan.target, code=code, message=message)
                )
            case None:
                _add_item(planned, batch, source, plan, capable, now=now, trace=trace)
    return planned


def _add_item(  # noqa: PLR0913 - keyword-only: the context of the item
    planned: Plan,
    batch: BatchRecord,
    source: FileRecord,
    plan: PairPlan,
    capable: Capabilities,
    *,
    now: int,
    trace: str | None,
) -> None:
    """Build the item of one pair into `planned`; a ConvertlyError becomes an entry error."""
    # The options as given, less those this converter leaves out: stored like a single
    # conversion's, so the reuse of earlier results works across both.
    kept: dict[str, JsonValue] = {k: v for k, v in batch.options.items() if k not in plan.dropped}
    try:
        checked = validate_conversion(source.format, plan.target, kept, check_requirements=False)
        item = build_item(
            source,
            checked,
            kept,
            owner=batch.owner,
            now=now,
            capable=capable,
            request_id=trace,
            batch=batch.id,
        )
    except ConvertlyError as exc:  # a missing tool is `missing_tool`
        planned.errors.append(
            UnpackError(entry=source.name, target=plan.target, code=exc.code, message=str(exc))
        )
        return
    planned.items.append(item)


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
    taken: list[FileRecord] = []
    try:
        await _unpack(job, redis, storage, taken)
    except Exception:  # a process boundary: the task is not redelivered, so end the batch
        logger.exception(f"Unpacking batch {job.batch_id} failed unexpectedly")
        await _abort(redis, job.batch_id, taken)
    finally:
        request_id.reset(token)


async def _abort(redis: Redis, batch_id: str, taken: list[FileRecord]) -> None:
    """Best effort after an unexpected error: end the batch and release what was taken."""
    try:
        batch = await load_batch(redis, batch_id)
        if batch is None or batch.source_archive is None:
            return
        message = "The zip could not be unpacked because of an internal error."
        await fail_and_release(redis, batch, taken, ErrorCode.INTERNAL_ERROR, message)
    except Exception:  # noqa: BLE001 - nothing more can be done; the scheduler's timeout ends it
        logger.warning(f"Could not end batch {batch_id} after an error; leaving it to the timeout")


async def _unpack(job: UnpackJob, redis: Redis, storage: Storage, taken: list[FileRecord]) -> None:
    prepared = await prepare(redis, storage, job.batch_id, taken=taken)
    if prepared is None:
        return
    batch, extraction = prepared.batch, prepared.extraction
    now = now_ms()
    capable = await worker_converters(redis)
    try:
        plan = plan_items(batch, extraction.files, capable, now=now, trace=job.request_id)
    except (InvalidOptionsError, UnsupportedConversionError) as exc:  # `as` needs parentheses
        await fail_and_release(redis, batch, extraction.files, exc.code, str(exc))
        return
    if not plan.items:
        message = "Nothing in this zip can be converted"
        await fail_and_release(redis, batch, extraction.files, ErrorCode.UNSUPPORTED, message)
        return
    await _create(redis, batch, extraction, plan, now=now)


async def _create(
    redis: Redis, batch: BatchRecord, extraction: Extraction, plan: Plan, *, now: int
) -> None:
    """Store the items and set the batch ``in_progress``, unless it stopped unpacking meanwhile."""
    stored = batch.model_copy(
        update={
            "status": BatchStatus.IN_PROGRESS,
            "skipped": plan.skipped,
            "unpack_errors": [*extraction.errors, *plan.errors],
            "extracted": extraction.extracted,
        }
    )
    members = sorted(str(m) for m in await redis.smembers(keys.convs_active(batch.owner)))
    script_keys, argv = create_batch_args(
        stored,
        plan.items,
        [item.id for item in plan.items],
        members,
        now=now,
        limit=settings.max_active_conversions,
        expect=BatchStatus.UNPACKING.value,
    )
    outcome = CreateBatchOutcome(
        int(await redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv))
    )
    match outcome:
        case CreateBatchOutcome.CREATED:
            logger.info(f"Batch {batch.id} unpacked into {len(plan.items)} items")
        case CreateBatchOutcome.NOT_UNPACKING:
            # Another delivery may have won the batch (now in_progress): its items list the files.
            current = await load_batch(redis, batch.id)
            if current is not None and current.status in {
                BatchStatus.CANCELLED,
                BatchStatus.FAILED,
            }:
                logger.info(f"Batch {batch.id} was ended while it unpacked; releasing its files")
                await _release(redis, batch, extraction.files)
        case CreateBatchOutcome.SOURCE_GONE:
            message = "A file of the zip is gone."
            await fail_and_release(redis, batch, extraction.files, ErrorCode.INVALID_INPUT, message)


async def _release(redis: Redis, batch: BatchRecord, files: list[FileRecord]) -> None:
    """Release the files taken for a batch that ended meanwhile (`RELEASE_FILE`)."""
    now = now_ms()
    for file in files:
        script_keys, argv = release_file_args(
            file.id, owner=batch.owner, sha256=file.sha256, now=now
        )
        await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)
