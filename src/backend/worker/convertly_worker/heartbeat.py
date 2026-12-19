"""The worker registry: each worker keeps ``worker:{id}`` alive while it runs.

The key expires three heartbeats after the last one, so a dead worker drops out of the
registry on its own. The API's ``/v1/ready`` counts live workers from these keys,
``/v1/formats`` and submit read the ``converters`` each worker can run, and the scheduler keeps
the Redis Functions library each worker calls (``functions``).
"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from convertly_core.framework import registry
from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.records import now_ms

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.settings import Settings

logger = logging.getLogger(__name__)

# Ids of the conversions this process is running; `tasks.process` keeps it current and every
# beat publishes it as ``current_jobs``.
CURRENT_JOBS: set[str] = set()


async def beat(redis: Redis, worker_id: str, *, settings: Settings, started_at: int) -> None:
    """Write this worker's registry entry and renew its TTL."""
    key = keys.worker(worker_id)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(
            key,
            mapping={
                "queue": settings.served_queue,
                "concurrency": settings.worker_concurrency,
                "current_jobs": json.dumps(sorted(CURRENT_JOBS)),
                "started_at": started_at,
                # When this list was taken: the scheduler trusts a missing job only from a
                # beat after the job started.
                "beat_at": now_ms(),
                # What this worker can convert; the API lists formats and picks queues from it.
                # Requirement checks are cached per process, so this costs nothing per beat.
                "converters": json.dumps(registry.available_names()),
                # The functions library this worker calls: the scheduler never deletes it.
                "functions": LIBRARY.name,
            },
        )
        pipe.expire(key, 3 * settings.worker_heartbeat_seconds)
        await pipe.execute()


async def run(redis: Redis, worker_id: str, *, settings: Settings) -> None:
    """Beat every ``worker_heartbeat_seconds`` until cancelled; Redis errors are retried."""
    started_at = now_ms()
    while True:
        try:
            await beat(redis, worker_id, settings=settings, started_at=started_at)
        except RedisError, OSError:
            logger.warning("Heartbeat failed; retrying")
        await asyncio.sleep(settings.worker_heartbeat_seconds)
