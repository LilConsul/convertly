"""Run one queued conversion: start it, convert with the core, store the result, finish it.

Delivery is at least once, so every status change is a compare-and-set script from
`convertly_core.infra.scripts`. A job runs only as the conversion's next attempt
(``attempts == job.attempt - 1``), so a redelivered copy of an attempt that already started is
skipped. While it runs, this worker holds the lease (``status = in_progress``, ``worker`` = this
worker), and only the lease holder can store a result or finish the conversion. A crash is
retried (the conversion goes back to the front of its session's pending list) until
`JOB_MAX_ATTEMPTS` starts; a `ConvertlyError` fails it at once.

A cancel request (``cancel = 1``, set by the API on a running conversion) is polled every
`CANCEL_POLL_SECONDS` while the job runs; the core stops the conversion (killing any program it
runs) and the job ends ``cancelled``.

A message with a `schema_version` newer than this worker knows is not failed: after a short pause
it goes back on the same queue unchanged, so a worker that knows it can take it (mixed versions
during a deploy lose nothing).

A conversion also has a deadline, `CONVERSION_TIMEOUT_SECONDS`. When it passes, the cancel flag is
set so the core stops, and the conversion ends ``failed`` with the error code ``timeout``, whatever
the thread then does (a later user cancel included). A thread that has not ended `_DEADLINE_GRACE_SECONDS`
after the deadline is left running and the conversion is finished without it.
"""

import asyncio
import logging
import shutil
import threading
import uuid
from pathlib import PurePath
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue, ValidationError
from redis.exceptions import RedisError
from taskiq.kicker import AsyncKicker

from convertly_core import ConversionCancelledError, ConvertlyError
from convertly_core.engine.jobs import CONVERT_TASK, JOB_SCHEMA_VERSION, Job, run_job
from convertly_core.infra import keys
from convertly_core.infra.job_secrets import JobSecretsError, open_options
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    RecordError,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import (
    FINISH,
    REQUEUE,
    START,
    SUCCEED,
    finish_args,
    finished_expiry,
    requeue_args,
    start_args,
    succeed_args,
)
from convertly_core.infra.storage import sha256_file
from convertly_core.settings import settings
from convertly_worker import heartbeat
from convertly_worker.progress import ProgressReporter

if TYPE_CHECKING:
    from redis.asyncio import Redis
    from taskiq import AsyncBroker

    from convertly_core.framework.models import ConversionResult
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

REQUEUE_DELAY_SECONDS: Final = 5  # pause before an unknown-version message goes back on the queue
_DEADLINE_GRACE_SECONDS: Final = 30  # how long a thread may take to stop once the deadline passed

UNEXPECTED: Final = StoredError(
    code="conversion_failed", message="The conversion failed unexpectedly."
)


class DeadlineError(Exception):
    """The conversion ran past `conversion_timeout_seconds`; the worker finishes it `failed`/`timeout`."""


async def process(
    payload: dict[str, JsonValue],
    *,
    redis: Redis,
    storage: Storage,
    worker_id: str,
    broker: AsyncBroker,
) -> None:
    """Run the conversion `payload` describes (a `Job` as JSON) as worker `worker_id`.

    A message of a newer schema version is put back on `broker`'s queue instead.
    """
    try:
        job = Job.model_validate(payload)
    except ValidationError:
        await _reject(payload, broker)
        return
    token = request_id.set(job.request_id)
    try:
        await _process(job, redis, storage, worker_id)
    finally:
        request_id.reset(token)


def _newer_version(payload: dict[str, JsonValue]) -> int | None:
    """The `schema_version` of `payload` when it is an int newer than this worker knows."""
    version = payload.get("schema_version")
    if isinstance(version, int) and not isinstance(version, bool) and version > JOB_SCHEMA_VERSION:
        return version
    return None


async def _reject(payload: dict[str, JsonValue], broker: AsyncBroker) -> None:
    """Re-kick a message of an unknown newer version; drop any other invalid one."""
    version = _newer_version(payload)
    if version is None:
        logger.error("Dropping a malformed job message")
        return
    logger.warning(
        f"Job message has schema version {version}, newer than {JOB_SCHEMA_VERSION}; "
        "putting it back on the queue for another worker"
    )
    await asyncio.sleep(REQUEUE_DELAY_SECONDS)  # do not spin on a queue only old workers read
    await AsyncKicker(task_name=CONVERT_TASK, broker=broker, labels={}).kiq(payload)


async def _load(redis: Redis, conv_id: str) -> ConversionRecord | None:
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    try:
        return ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    except RecordError:
        logger.exception(f"Conversion {conv_id} has a malformed record")
        return None


def _public_message(exc: ConvertlyError, job: Job) -> str:
    """The error message without storage paths or blob names."""
    message = str(exc)
    for private, public in (
        (str(job.out_dir), "the output folder"),
        (str(job.source), "the input file"),
        (job.source.name, "the input file"),
    ):
        message = message.replace(private, public)
    return message


async def _process(job: Job, redis: Redis, storage: Storage, worker_id: str) -> None:
    conv = await _load(redis, job.conversion_id)
    if conv is None:
        logger.warning(f"Skipping job for unknown conversion {job.conversion_id}")
        return
    script_keys, argv = start_args(conv, attempt=job.attempt, worker=worker_id, now=now_ms())
    started = await redis.eval(START, len(script_keys), *script_keys, *argv)
    if started not in {1, -1}:
        # Another delivery runs or ran this attempt: its work dir is not ours to remove.
        logger.info(f"Conversion {conv.id} attempt {job.attempt} is not due; skipping")
        return
    try:
        if started == -1:
            logger.info(f"Conversion {conv.id} was cancelled before it started")
            await _finish(redis, conv, ConversionStatus.CANCELLED, worker=None, errors=[])
            return
        conv = conv.model_copy(update={"attempts": job.attempt})
        heartbeat.CURRENT_JOBS.add(conv.id)  # the heartbeat publishes it as current_jobs
        try:
            await _convert(job, conv, redis, storage, worker_id)
        finally:
            heartbeat.CURRENT_JOBS.discard(conv.id)
    finally:
        await asyncio.to_thread(shutil.rmtree, job.out_dir, ignore_errors=True)


async def _convert(
    job: Job, conv: ConversionRecord, redis: Redis, storage: Storage, worker_id: str
) -> None:
    logger.info(f"Converting {conv.id}: {conv.source_format} -> {conv.target}")
    # Storing the result is inside the try too: a disk or Redis error there must not leave the
    # conversion in progress with its source pinned.
    try:
        reporter = ProgressReporter(redis, conv, worker_id, asyncio.get_running_loop())
        secrets = open_options(conv.id, conv.sealed_secrets) if conv.has_secrets else None
        result = await _run_cancellable(job, redis, reporter, secrets=secrets)
        await reporter.packaging()
        await _succeed(redis, storage, conv, result, worker_id)
    except DeadlineError:
        seconds = settings.conversion_timeout_seconds
        logger.warning(f"Conversion {conv.id} ran past the {seconds:g} s conversion timeout")
        error = StoredError(
            code="timeout", message=f"The conversion took longer than {seconds:g} seconds."
        )
        await _finish(redis, conv, ConversionStatus.FAILED, worker=worker_id, errors=[error])
    except ConversionCancelledError:
        logger.info(f"Conversion {conv.id} was cancelled while it ran")
        await _finish(redis, conv, ConversionStatus.CANCELLED, worker=worker_id, errors=[])
    except ConvertlyError as exc:
        logger.info(f"Conversion {conv.id} failed: {exc.code}")
        error = StoredError(code=exc.code, message=_public_message(exc, job))
        await _finish(redis, conv, ConversionStatus.FAILED, worker=worker_id, errors=[error])
    except JobSecretsError as exc:
        logger.error(f"Conversion {conv.id}: {exc}")  # noqa: TRY400 - log the fixed message only
        await _finish(redis, conv, ConversionStatus.FAILED, worker=worker_id, errors=[UNEXPECTED])
    except Exception:
        logger.exception(f"Conversion {conv.id} crashed on attempt {conv.attempts}")
        await _crashed(redis, conv, worker_id)


async def _run_cancellable(
    job: Job, redis: Redis, reporter: ProgressReporter, *, secrets: dict[str, str] | None
) -> ConversionResult:
    """Run `job` in a thread while a poller watches its cancel flag; the core polls the event.

    Raises `DeadlineError` once the deadline has passed, whatever the thread did meanwhile.
    """
    cancelled = threading.Event()
    timed_out = asyncio.Event()
    poller = asyncio.create_task(_watch_cancel(redis, job.conversion_id, cancelled))
    deadline = asyncio.create_task(_watch_deadline(timed_out, cancelled))
    try:
        try:
            work = asyncio.ensure_future(
                asyncio.to_thread(
                    run_job, job, secrets=secrets, cancelled=cancelled.is_set, progress=reporter
                )
            )
            work.add_done_callback(_consume)
            await asyncio.wait([work, deadline], return_when=asyncio.FIRST_COMPLETED)
            if timed_out.is_set():
                await _await_grace(work, job.conversion_id)
                raise DeadlineError
            return work.result()
        finally:
            await reporter.flush()  # writes queued by the thread land before what follows
    finally:
        poller.cancel()
        deadline.cancel()
        # Waits for both to end without swallowing a cancellation of this task.
        await asyncio.wait([poller, deadline])


def _consume[T](work: asyncio.Future[T]) -> None:
    """Mark the outcome of `work` as seen, so an abandoned thread's error is not logged twice."""
    if not work.cancelled():
        work.exception()


async def _await_grace[T](work: asyncio.Future[T], conv_id: str) -> None:
    """Give the thread `_DEADLINE_GRACE_SECONDS` to end after the deadline; then leave it."""
    done, _ = await asyncio.wait([work], timeout=_DEADLINE_GRACE_SECONDS)
    if not done:
        logger.error(
            f"Conversion {conv_id} did not stop {_DEADLINE_GRACE_SECONDS:g} s after its deadline; "
            "leaving its thread running"
        )


async def _watch_deadline(timed_out: asyncio.Event, cancelled: threading.Event) -> None:
    """After `conversion_timeout_seconds`, mark the conversion timed out and ask the core to stop."""
    await asyncio.sleep(settings.conversion_timeout_seconds)
    timed_out.set()
    cancelled.set()


async def _watch_cancel(redis: Redis, conv_id: str, cancelled: threading.Event) -> None:
    """Set `cancelled` once ``conv:{id}.cancel`` is 1; checks every `CANCEL_POLL_SECONDS`."""
    while not cancelled.is_set():
        await asyncio.sleep(settings.cancel_poll_seconds)
        try:
            if await redis.hget(keys.conv(conv_id), "cancel") == "1":
                cancelled.set()
        except RedisError, OSError:
            logger.warning(f"Could not check conversion {conv_id} for a cancel; retrying")


async def _crashed(redis: Redis, conv: ConversionRecord, worker_id: str) -> None:
    """Retry the conversion while it has starts left, else fail it."""
    if conv.attempts < settings.job_max_attempts:
        script_keys, argv = requeue_args(conv, worker=worker_id)
        if await redis.eval(REQUEUE, len(script_keys), *script_keys, *argv):
            logger.info(f"Conversion {conv.id} requeued for another attempt")
        return
    await _finish(redis, conv, ConversionStatus.FAILED, worker=worker_id, errors=[UNEXPECTED])


async def _finish(
    redis: Redis,
    conv: ConversionRecord,
    status: ConversionStatus,
    *,
    worker: str | None,
    errors: list[StoredError],
) -> None:
    script_keys, argv = finish_args(conv, status, worker=worker, errors=errors, now=now_ms())
    await redis.eval(FINISH, len(script_keys), *script_keys, *argv)


async def _result_name(redis: Redis, conv: ConversionRecord, output: PurePath) -> str:
    source_name = await redis.hget(keys.file(conv.source_file), "name")
    stem = PurePath(str(source_name)).stem if source_name is not None else "result"
    return f"{stem}{output.suffix}"


async def _succeed(
    redis: Redis,
    storage: Storage,
    conv: ConversionRecord,
    result: ConversionResult,
    worker_id: str,
) -> None:
    output = result.output
    sha = await asyncio.to_thread(sha256_file, output)
    size = (await asyncio.to_thread(output.stat)).st_size
    fmt = "zip" if result.files else result.target_format  # several outputs are zipped
    name = await _result_name(redis, conv, output)
    await asyncio.to_thread(storage.save_file, output, sha)
    now = now_ms()
    record = FileRecord(
        id=_new_id(),
        owner=conv.owner,
        name=name,
        size=size,
        format=fmt,
        sha256=sha,
        created_at=now,
        expires_at=finished_expiry(now),  # what SUCCEED sets on the conversion
        kind="result",
    )
    script_keys, argv = succeed_args(conv, record, worker=worker_id, now=now, report=result.report)
    # A blob already stored kept `output` until SUCCEED took its reference: the scheduler may
    # have deleted that orphan blob meanwhile, so put the bytes back. When SUCCEED raised, it may
    # have taken the reference all the same: keep the bytes too (reconciliation removes a blob
    # nothing references). Only a definite 0 discards them.
    try:
        done = await redis.eval(SUCCEED, len(script_keys), *script_keys, *argv)
    except BaseException:
        await asyncio.to_thread(storage.finish_save, output, sha)
        raise
    if done:
        await asyncio.to_thread(storage.finish_save, output, sha)
    else:
        await asyncio.to_thread(output.unlink, missing_ok=True)
    if done:
        logger.info(f"Conversion {conv.id} succeeded")
    else:
        logger.info(f"Conversion {conv.id} is no longer ours; result discarded")


def _new_id() -> str:
    return uuid.uuid4().hex
