"""Run one queued conversion: claim it, convert with the core, store the result, finish it.

Delivery is at least once, so every status change is a compare-and-set Lua script: a job
runs only from ``not_started`` or ``in_progress`` (a redelivery after a dead worker), and a
finished conversion is never moved back. The final status, the result's file record and the
removal of the source file's pin happen in one script.
"""

import asyncio
import json
import logging
import shutil
import uuid
from pathlib import PurePath
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue, ValidationError

from convertly_core import ConvertlyError
from convertly_core.engine.jobs import Job, run_job
from convertly_core.infra import keys
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import (
    ConversionRecord,
    FileRecord,
    RecordError,
    StoredError,
    now_ms,
)
from convertly_core.infra.storage import sha256_file

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.framework.models import ConversionResult
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# Claim the conversion: 1 when it may run, 0 when it is finished (or gone).
# KEYS: conv:{id}   ARGV: now
_START: Final = """
local status = redis.call('HGET', KEYS[1], 'status')
if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', 'in_progress', 'started_at', ARGV[1],
  'stage', 'start', 'percent', 0)
return 1
"""

# Store the result file, mark the conversion succeeded and unpin its source: 1, or 0 when
# the conversion is no longer in progress (then nothing changes).
# KEYS: conv, file:{result}, files:owner, blob, files:expiry, file:{source}:pins, blobs:orphan
# ARGV: now, conv id, result id, sha256, size, expires_at, then the file hash's pairs.
_SUCCEED: Final = """
if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[2], unpack(ARGV, 7))
redis.call('ZADD', KEYS[3], ARGV[1], ARGV[3])
redis.call('HINCRBY', KEYS[4], 'refs', 1)
redis.call('HSETNX', KEYS[4], 'size', ARGV[5])
redis.call('HSETNX', KEYS[4], 'created_at', ARGV[1])
redis.call('ZADD', KEYS[5], ARGV[6], ARGV[3])
redis.call('ZREM', KEYS[7], ARGV[4])
redis.call('HSET', KEYS[1], 'status', 'succeeded', 'result_file', ARGV[3],
  'finished_at', ARGV[1], 'stage', 'done', 'percent', 100)
redis.call('SREM', KEYS[6], ARGV[2])
return 1
"""

# Mark the conversion failed and unpin its source: 1, or 0 when no longer in progress.
# KEYS: conv, file:{source}:pins   ARGV: now, conv id, errors (JSON)
_FAIL: Final = """
if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', 'failed', 'errors', ARGV[3], 'finished_at', ARGV[1])
redis.call('SREM', KEYS[2], ARGV[2])
return 1
"""

UNEXPECTED: Final = StoredError(
    code="conversion_failed", message="The conversion failed unexpectedly."
)


async def process(payload: dict[str, JsonValue], *, redis: Redis, storage: Storage) -> None:
    """Run the conversion `payload` describes (a `Job` as JSON)."""
    try:
        job = Job.model_validate(payload)
    except ValidationError:
        logger.error("Dropping a malformed job message")  # noqa: TRY400 - no traceback needed
        return
    token = request_id.set(job.request_id)
    try:
        await _process(job, redis, storage)
    finally:
        await asyncio.to_thread(shutil.rmtree, job.out_dir, ignore_errors=True)
        request_id.reset(token)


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


async def _process(job: Job, redis: Redis, storage: Storage) -> None:
    conv = await _load(redis, job.conversion_id)
    if conv is None:
        logger.warning(f"Skipping job for unknown conversion {job.conversion_id}")
        return
    if not await redis.eval(_START, 1, keys.conv(conv.id), str(now_ms())):
        logger.info(f"Conversion {conv.id} is already finished; skipping")
        return
    logger.info(f"Converting {conv.id}: {conv.source_format} -> {conv.target}")
    # Storing the result is inside the try too: a disk or Redis error there must not leave the
    # conversion in progress with its source pinned.
    try:
        result = await asyncio.to_thread(run_job, job)
        await _succeed(redis, storage, conv, result)
    except ConvertlyError as exc:
        logger.info(f"Conversion {conv.id} failed: {exc.code}")
        await _fail(redis, conv, StoredError(code=exc.code, message=_public_message(exc, job)))
    except Exception:
        logger.exception(f"Conversion {conv.id} crashed")
        await _fail(redis, conv, UNEXPECTED)


async def _fail(redis: Redis, conv: ConversionRecord, error: StoredError) -> None:
    await redis.eval(
        _FAIL,
        2,
        keys.conv(conv.id),
        keys.file_pins(conv.source_file),
        str(now_ms()),
        conv.id,
        json.dumps([error]),
    )


async def _result_name(redis: Redis, conv: ConversionRecord, output: PurePath) -> str:
    source_name = await redis.hget(keys.file(conv.source_file), "name")
    stem = PurePath(str(source_name)).stem if source_name is not None else "result"
    return f"{stem}{output.suffix}"


async def _succeed(
    redis: Redis, storage: Storage, conv: ConversionRecord, result: ConversionResult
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
        expires_at=conv.expires_at,
        kind="result",
    )
    done = await redis.eval(
        _SUCCEED,
        7,
        keys.conv(conv.id),
        keys.file(record.id),
        keys.files_owner(conv.owner),
        keys.blob(sha),
        keys.FILES_EXPIRY,
        keys.file_pins(conv.source_file),
        keys.BLOBS_ORPHAN,
        str(now),
        conv.id,
        record.id,
        sha,
        str(size),
        str(record.expires_at),
        *[item for pair in record.to_hash().items() for item in pair],
    )
    if done:
        logger.info(f"Conversion {conv.id} succeeded")
    else:
        logger.info(f"Conversion {conv.id} finished elsewhere; result discarded")


def _new_id() -> str:
    return uuid.uuid4().hex
