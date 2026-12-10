"""Submitting conversions and reading them back. The API never converts: it queues the id."""

import hashlib
import json
import re
from functools import partial
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    ErrorTargetOut,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.ids import new_id
from convertly_api.common.pagination import PageStart, Window, walk_index
from convertly_api.conversions import repository
from convertly_api.conversions.body import conversion_fields
from convertly_api.conversions.schemas import ConversionIn
from convertly_api.files import repository as files
from convertly_api.files.service import store_upload
from convertly_api.system import repository as workers
from convertly_core import UnsupportedConversionError, __version__, validate_conversion
from convertly_core.infra import keys
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    now_ms,
    reuse_key,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_api.conversions.schemas import ConversionListQuery
    from convertly_api.files.uploads import Upload
    from convertly_api.sessions.service import Session
    from convertly_api.system.repository import Capabilities
    from convertly_core.engine.conversion import CheckedConversion
    from convertly_core.infra.storage import Storage

# How long a claimed Idempotency-Key stays `processing` before a retry may claim it again: a
# request killed between claim and complete blocks retries this long, not a whole TTL.
IDEMPOTENCY_CLAIM_SECONDS: Final = 60
_KEY_PATTERN: Final = re.compile(r"[\x20-\x7e]{1,255}")


def _queue(checked: CheckedConversion, size: int, capable: Capabilities) -> str:
    """The queue to run on: one whose live workers have the converter, else one that may.

    The preferred queue is `slow` for a slow converter or an input of `slow_queue_min_size`
    bytes or more, else `fast`. A queue whose live workers list the converter wins, the
    preferred one first. Otherwise the job waits on a queue whose workers are unknown (none
    live, as while they restart, or an older worker that lists nothing), the preferred one
    first, so a deploy never turns a submit into an error.

    Raises:
        MissingToolHttpError: ``501 missing_tool`` when every queue has live workers that list their
            converters and none lists this one.
    """
    slow = checked.queue == "slow" or size >= settings.slow_queue_min_size
    order = ("slow", "fast") if slow else ("fast", "slow")
    for queue in order:
        known = capable.get(queue)
        if known is not None and checked.converter in known:
            return queue
    for queue in order:
        if capable.get(queue) is None:
            return queue
    raise MissingToolHttpError(checked.converter)


def _check(body: ConversionIn, source_format: str) -> CheckedConversion:
    """Validate target and options against the converter, before anything is stored."""
    if len(body.targets) > 1:
        raise BatchNotSupportedHttpError
    try:
        # Workers, not the API image, have the tools: `_queue` asks them who can run it.
        return validate_conversion(
            source_format, body.targets[0], body.options, check_requirements=False
        )
    except UnsupportedConversionError as exc:
        raise UnsupportedHttpError.of(exc) from None


def check_idempotency_key(key: str) -> None:
    """Check an ``Idempotency-Key`` before anything is stored.

    Raises:
        InvalidFieldHttpError: It is not 1 to 255 printable ASCII characters.
    """
    _valid_key(key)


def _valid_key(key: str) -> str:
    if not _KEY_PATTERN.fullmatch(key):
        raise InvalidFieldHttpError(
            "Idempotency-Key must be 1 to 255 printable ASCII characters.",
            target=ErrorTargetOut(type="header", name="Idempotency-Key"),
        )
    return key


def _hash_of(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def submit_upload(
    redis: Redis, storage: Storage, upload: Upload, *, owner: str, idempotency_key: str | None
) -> ConversionRecord:
    """Store (or dedup to) the session's file, then submit a conversion of it.

    The file stays a normal file of the session when the submit fails. For `idempotency_key`
    the request is the file's hash plus its targets and options, so a retry of the same file
    and fields returns the same conversion.
    """
    record, _ = await store_upload(redis, storage, upload, owner=owner)
    targets, options = conversion_fields(upload.fields)
    body = ConversionIn(file_id=record.id, targets=targets, options=options)
    body_hash = _hash_of({"sha256": record.sha256, "targets": targets, "options": options})
    return await submit(
        redis, body, owner=owner, idempotency_key=idempotency_key, body_hash=body_hash
    )


async def submit(
    redis: Redis,
    body: ConversionIn,
    *,
    owner: str,
    idempotency_key: str | None = None,
    body_hash: str | None = None,
) -> ConversionRecord:
    """Validate, pin the source file, store the conversion and queue it for the scheduler.

    With an `idempotency_key`, a retry of the same request returns the original conversion;
    the same key with another body is ``409``, and so is the key while its first request runs.
    `body_hash` identifies the request for the key; by default it is the hash of `body`.
    """
    if idempotency_key is None:
        return await _create(redis, body, owner=owner)
    key = _valid_key(idempotency_key)
    if body_hash is None:
        body_hash = _hash_of(body.model_dump(mode="json"))
    while True:
        outcome, conv_id = await repository.claim_idempotency(
            redis, owner, key, body_hash, ttl_ms=IDEMPOTENCY_CLAIM_SECONDS * 1000
        )
        match outcome:
            case "reused":
                raise IdempotencyKeyReusedHttpError
            case "in_progress":
                raise RequestInProgressHttpError
            case "done":
                original = await repository.get_conversion(redis, conv_id or "", owner=owner)
                if original is not None:
                    return original
                await repository.release_idempotency(redis, owner, key)  # it expired: go again
            case "new":
                return await _create_claimed(redis, body, owner=owner, key=key)


async def _create_claimed(
    redis: Redis, body: ConversionIn, *, owner: str, key: str
) -> ConversionRecord:
    """Create the conversion for a claimed key; any failure frees the key for a retry."""
    try:
        record = await _create(redis, body, owner=owner)
        await repository.complete_idempotency(
            redis, owner, key, record.id, ttl_ms=settings.idempotency_ttl_seconds * 1000
        )
    except BaseException:
        await repository.release_idempotency(redis, owner, key)
        raise
    return record


async def _create(redis: Redis, body: ConversionIn, *, owner: str) -> ConversionRecord:
    """Validate, pin the source file, store the conversion and queue it."""
    now = now_ms()
    source = await files.get_file(redis, body.file_id, owner=owner, now=now)
    if source is None:
        raise NotFoundHttpError("File")
    checked = _check(body, source.format)
    key = reuse_key(
        sha256=source.sha256,
        target=checked.target,
        options=body.options,
        converter=checked.converter,
        version=__version__,
    )
    earlier = await _reusable(redis, owner, key, now=now)
    if earlier is not None:
        return earlier
    queue = _queue(checked, source.size, await workers.worker_converters(redis))
    record = ConversionRecord(
        id=new_id(),
        owner=owner,
        source_file=source.id,
        source_format=source.format,
        target=checked.target,
        converter=checked.converter,
        options=body.options,
        status=ConversionStatus.NOT_STARTED,
        stage=ProgressStage.QUEUED,
        queue=queue,
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        request_id=request_id.get(),
        reuse_key=key,
    )
    if not await repository.create_conversion(redis, record, now=now):
        raise NotFoundHttpError("File")
    return record


async def _reusable(redis: Redis, owner: str, key: str, *, now: int) -> ConversionRecord | None:
    """The session's earlier succeeded conversion for `key`, if its result is still there."""
    conv_id = await repository.get_reuse(redis, owner, key)
    if conv_id is None:
        return None
    earlier = await repository.get_conversion(redis, conv_id, owner=owner)
    if earlier is None or earlier.status is not ConversionStatus.SUCCEEDED:
        return None
    if earlier.result_file is None:
        return None
    result = await files.get_file(redis, earlier.result_file, owner=owner, now=now)
    return earlier if result is not None else None


async def owned_conversion(
    redis: Redis, conversion_id: str, session: Session | None
) -> ConversionRecord:
    """The session's conversion; ``404`` for anything else, another session's included."""
    if session is None:
        raise NotFoundHttpError("Conversion")
    record = await repository.get_conversion(redis, conversion_id, owner=session.owner)
    if record is None:
        raise NotFoundHttpError("Conversion")
    return record


async def list_owned(
    redis: Redis, session: Session | None, query: ConversionListQuery
) -> Window[ConversionRecord]:
    """A page of the session's conversions and where its neighbours start.

    Empty without a session. The ``start`` token is checked either way (the filters were when
    the query was parsed).
    """
    start = None if query.start is None else PageStart.decode(query.start)
    if session is None:
        return Window(items=[], next=None, prev=None)
    return await walk_index(
        redis,
        keys.convs_owner(session.owner),
        start=start,
        limit=query.limit,
        load=partial(repository.load_conversions, redis),
        keep=query.matches,
    )


async def cancel(
    redis: Redis, conversion_id: str, session: Session | None
) -> tuple[ConversionRecord, bool]:
    """Cancel the session's conversion; return it and whether its worker has yet to stop it.

    A queued conversion is cancelled at once. A running one gets a cancel request, which its
    worker acts on within ``CANCEL_POLL_SECONDS`` (then the flag is True). A finished one is
    left as it is, its result included. Another session's conversion is ``404``.
    """
    record = await owned_conversion(redis, conversion_id, session)
    outcome = await repository.cancel_conversion(redis, record, now=now_ms())
    if outcome == "":
        raise NotFoundHttpError("Conversion")  # it expired in the meantime
    current = await owned_conversion(redis, conversion_id, session)
    return current, outcome == "requested"
