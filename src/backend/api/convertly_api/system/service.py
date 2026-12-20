"""Readiness checks and the list of supported conversions."""

import asyncio
import logging
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import ServiceUnavailableHttpError, UnknownFilterValueHttpError
from convertly_api.system import repository
from convertly_api.system.schemas import FormatsOut, LimitsOut, RateLimitsOut, ReadyOut
from convertly_core.framework.catalog import (
    CatalogFilter,
    CatalogFilterError,
    catalog,
    filter_catalog,
)
from convertly_core.infra.items import availability, worker_converters
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

# The worker's `WORKER_QUEUE` values.
QUEUES: Final = ("fast", "slow")


def _storage_writable(storage: Storage) -> bool:
    try:
        probe = storage.temp_path(".ready")
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError:
        return False
    return True


def _disk_has_room(storage: Storage) -> bool:
    try:
        return storage.free_space() >= settings.min_free_space
    except OSError:
        return False


async def readiness(redis: Redis, storage: Storage) -> ReadyOut:
    """Redis answers, storage is writable with room, a worker is live per queue; else ``503``."""
    redis_ok = await repository.redis_answers(redis)
    counts = await repository.live_workers_by_queue(redis) if redis_ok else {}
    storage_ok = await asyncio.to_thread(_storage_writable, storage)
    disk_ok = await asyncio.to_thread(_disk_has_room, storage)
    problems = [
        message
        for ok, message in (
            (redis_ok, "Redis is not reachable."),
            (storage_ok, "Storage is not writable."),
            (disk_ok, "Storage is almost full."),
            *((counts.get(q, 0) > 0, f"No worker is live on the {q} queue.") for q in QUEUES),
        )
        if not ok
    ]
    if problems:
        logger.warning(f"Not ready: {' '.join(problems)}")
        raise ServiceUnavailableHttpError(*problems)
    return ReadyOut(
        status="ready",
        redis=redis_ok,
        storage=storage_ok,
        disk=disk_ok,
        workers=sum(counts.values()),
        queues={q: counts.get(q, 0) for q in QUEUES},
    )


async def supported_formats(redis: Redis, f: CatalogFilter) -> FormatsOut:
    """The core catalog cut down by `f`, a converter `available` when some live worker can run it.

    A queue whose workers are unknown (an older worker without ``converters``) may run
    anything, so it makes every conversion available. The API's own image is not asked.
    """
    found = catalog(availability(await worker_converters(redis)))
    try:
        found = filter_catalog(found, f)
    except CatalogFilterError as err:
        raise UnknownFilterValueHttpError(err.problems) from err
    return FormatsOut(
        categories=found.categories, formats=found.formats, converters=found.converters
    )


def limits() -> LimitsOut:
    rate_limits = (
        RateLimitsOut(
            session=settings.rate_limit_session_per_minute,
            upload=settings.rate_limit_upload_per_minute,
            write=settings.rate_limit_write_per_minute,
            read=settings.rate_limit_read_per_minute,
        )
        if settings.rate_limits_enabled
        else None
    )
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
        max_input_size=int(settings.core.max_input_size),
        max_image_pixels=settings.core.max_image_pixels,
        max_media_duration=settings.core.max_media_seconds,
        conversion_timeout_seconds=settings.conversion_timeout_seconds,
        queue_timeout_seconds=settings.queue_timeout_seconds,
        rate_limits=rate_limits,
    )
