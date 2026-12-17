"""Readiness checks and the list of supported conversions."""

import asyncio
import logging
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import ServiceUnavailableHttpError
from convertly_api.system import repository
from convertly_api.system.schemas import FormatsOut, LimitsOut, ReadyOut
from convertly_core.framework.catalog import catalog
from convertly_core.infra.items import worker_converters
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.framework.converter import Converter
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

NO_WORKER_REASON: Final = "No running worker can do this conversion."


def _storage_writable(storage: Storage) -> bool:
    try:
        probe = storage.temp_path(".ready")
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError:
        return False
    return True


async def readiness(redis: Redis, storage: Storage) -> ReadyOut:
    """Redis answers, storage is writable and a worker is live; otherwise ``503``."""
    redis_ok = await repository.redis_answers(redis)
    workers = await repository.live_workers(redis) if redis_ok else 0
    storage_ok = await asyncio.to_thread(_storage_writable, storage)
    problems = [
        message
        for ok, message in (
            (redis_ok, "Redis is not reachable."),
            (storage_ok, "Storage is not writable."),
            (workers > 0, "No worker is live."),
        )
        if not ok
    ]
    if problems:
        logger.warning(f"Not ready: {' '.join(problems)}")
        raise ServiceUnavailableHttpError(*problems)
    return ReadyOut(status="ready", redis=redis_ok, storage=storage_ok, workers=workers)


async def supported_formats(redis: Redis) -> FormatsOut:
    """The core catalog, a converter `available` when some live worker can run it.

    A queue whose workers are unknown (an older worker without ``converters``) may run
    anything, so it makes every conversion available. The API's own image is not asked.
    """
    capable = await worker_converters(redis)
    unknown = any(known is None for known in capable.values())
    names = set().union(*(known for known in capable.values() if known is not None))

    def by_workers(cls: type[Converter]) -> str | None:
        return None if unknown or cls.name in names else NO_WORKER_REASON

    found = catalog(by_workers)
    return FormatsOut(
        categories=found.categories, formats=found.formats, converters=found.converters
    )


def limits() -> LimitsOut:
    return LimitsOut(
        max_upload_size=settings.max_upload_size,
        max_batch_items=settings.max_batch_items,
        max_batch_bytes=settings.batch_bytes_limit,
        max_open_batches=settings.max_open_batches,
        file_ttl_seconds=settings.file_ttl_seconds,
        session_storage_quota=settings.session_storage_quota,
        max_active_conversions=settings.max_active_conversions,
        max_zip_uncompressed_size=settings.zip_uncompressed_limit,
        max_zip_ratio=settings.max_zip_ratio,
    )
