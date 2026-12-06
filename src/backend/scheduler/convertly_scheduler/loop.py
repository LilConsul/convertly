"""The scheduler loop: wait for the lock, then run the periodic jobs while holding it."""

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from convertly_scheduler import lock

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from redis.asyncio import Redis

    from convertly_core.settings import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Periodic:
    """A job the leader runs: `run` every `every_seconds` (0 means on every tick)."""

    name: str
    every_seconds: float
    run: Callable[[], Awaitable[None]]


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    """Sleep `seconds`, or less when `stop` is set."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


async def _guarded(job: Periodic) -> None:
    """Run one job; its failure is logged and never reaches the loop."""
    try:
        await job.run()
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception(f"Scheduler job {job.name} failed")


async def _lead(
    redis: Redis,
    jobs: Sequence[Periodic],
    holder: str,
    stop: asyncio.Event,
    settings: Settings,
) -> None:
    """Run the jobs while the lock can be renewed; return once it is lost or `stop` is set.

    Jobs run as tasks of their own, so a slow one never delays the renewal. A job still
    running when it is due again is skipped; every running job is cancelled on the way out.
    """
    ttl_ms = int(settings.scheduler_lock_seconds * 1000)
    last_start: dict[str, float] = {}
    running: dict[str, asyncio.Task[None]] = {}
    try:
        while not stop.is_set():
            try:
                renewed = await lock.renew(redis, holder, ttl_ms=ttl_ms)
            except RedisError:
                logger.exception("Scheduler could not renew its lock")
                renewed = False
            if not renewed:
                logger.warning("Scheduler lost its lock")
                return
            now = time.monotonic()
            for job in jobs:
                busy = job.name in running and not running[job.name].done()
                due = job.name not in last_start or now - last_start[job.name] >= job.every_seconds
                if due and not busy:
                    last_start[job.name] = now
                    running[job.name] = asyncio.create_task(_guarded(job))
            await _sleep(stop, settings.scheduler_tick_seconds)
    finally:
        for task in running.values():
            task.cancel()
        await asyncio.gather(*running.values(), return_exceptions=True)


async def run(
    redis: Redis,
    *,
    jobs: Sequence[Periodic],
    holder: str,
    stop: asyncio.Event,
    settings: Settings,
) -> None:
    """Wait for the lock, lead while holding it, and start over when it is lost.

    Returns once `stop` is set, after releasing the lock if this process held it.
    """
    ttl_ms = int(settings.scheduler_lock_seconds * 1000)
    try:
        while not stop.is_set():
            try:
                acquired = await lock.acquire(redis, holder, ttl_ms=ttl_ms)
            except RedisError:
                logger.exception("Scheduler could not reach Redis")
                acquired = False
            if not acquired:
                await _sleep(stop, settings.scheduler_tick_seconds)
                continue
            logger.info(f"Scheduler {holder} holds the lock")
            await _lead(redis, jobs, holder, stop, settings)
    finally:
        # Shielded: a cancelled loop must still give the lock up (swallow only Redis errors).
        with contextlib.suppress(RedisError):
            await asyncio.shield(lock.release(redis, holder))
