"""``convertly-scheduler``: dispatch, requeue and clean up, as the one scheduler holding the lock."""

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from typing import TYPE_CHECKING

from redis.asyncio import Redis
from redis.exceptions import RedisError
from taskiq.exceptions import SendTaskError
from taskiq_redis import RedisStreamBroker

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.loader import load_at_startup
from convertly_core.infra.logs import Service, configure_logging
from convertly_core.infra.records import now_ms
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings, settings
from convertly_scheduler import batches, cleanup, dispatcher, loop, queue_timeout, recovery
from convertly_scheduler.libraries import OldLibraries

if TYPE_CHECKING:
    from collections.abc import Mapping

    from taskiq import AsyncBroker

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)


def redis_client(config: Settings) -> Redis:
    """A Redis client whose calls give up after `redis_timeout_seconds`."""
    return Redis.from_url(
        config.redis_url,
        decode_responses=True,
        socket_timeout=config.redis_timeout_seconds,
        socket_connect_timeout=config.redis_timeout_seconds,
    )


def holder_id() -> str:
    """This process's id in ``scheduler:lock``: ``hostname:pid:uuid``."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"


def _stop_on_signals(stop: asyncio.Event) -> None:
    """Set `stop` on SIGTERM and SIGINT; Windows has no `add_signal_handler`."""
    running = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            running.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: running.call_soon_threadsafe(stop.set))


def dispatch_job(
    redis: Redis, storage: Storage, brokers: Mapping[str, AsyncBroker]
) -> loop.Periodic:
    """Every tick: dispatch each queue's waiting jobs, then refresh their queue positions.

    Each queue on its own: an error in one does not hold up the other.
    """

    async def run() -> None:
        for queue in brokers:
            try:
                await dispatcher.dispatch(redis, storage, brokers, queue=queue)
                await dispatcher.write_positions(redis, queue=queue)
            except RedisError, OSError, SendTaskError:
                logger.exception(f"Dispatching the {queue} queue failed")

    return loop.Periodic("dispatch", settings.scheduler_tick_seconds, run)


def batches_job(redis: Redis, broker: AsyncBroker) -> loop.Periodic:
    """Every tick: queue zip unpacks on `broker`, release held items, publish, finish batches."""

    async def run() -> None:
        await batches.tick_batches(redis, broker, now=now_ms())

    return loop.Periodic("batches", settings.scheduler_tick_seconds, run)


def recover_job(redis: Redis) -> loop.Periodic:
    """Every cleanup interval: requeue the conversions whose worker died, drop dead consumers."""

    async def run() -> None:
        await recovery.recover_lost_jobs(redis)
        await recovery.reap_dead_consumers(redis)

    return loop.Periodic("recover", settings.cleanup_interval_seconds, run)


def cleanup_job(redis: Redis, storage: Storage) -> loop.Periodic:
    """Every cleanup interval: fail overdue queued work, release expired files, delete orphans.

    In this order, so a blob whose grace has passed goes in the same run as its last file. Then
    the functions libraries of old releases go (`OldLibraries`).
    """
    libraries = OldLibraries()

    async def run() -> None:
        await queue_timeout.fail_waiting_too_long(redis, now=now_ms())
        await queue_timeout.fail_held_too_long(redis, now=now_ms())
        await cleanup.sweep_expired_files(redis, now=now_ms())
        await cleanup.delete_orphan_blobs(redis, storage, now=now_ms())
        await cleanup.remove_dead_work_dirs(redis, storage, now=now_ms())
        await libraries.sweep(redis, now=now_ms())

    return loop.Periodic("cleanup", settings.cleanup_interval_seconds, run)


def reconcile_job(redis: Redis, storage: Storage) -> loop.Periodic:
    """Every reconcile interval: check the disk against Redis."""

    async def run() -> None:
        await cleanup.reconcile(redis, storage, now=now_ms())

    return loop.Periodic("reconcile", settings.reconcile_interval_seconds, run)


async def _main() -> None:
    stop = asyncio.Event()
    _stop_on_signals(stop)
    # Undone in reverse order on exit, each step even if an earlier one raised.
    async with contextlib.AsyncExitStack() as stack:
        stack.callback(logger.info, "Scheduler stopped")
        redis = await stack.enter_async_context(redis_client(settings))
        await load_at_startup(redis, LIBRARY)
        # The scheduler only kicks jobs into the streams, it never consumes them.
        brokers = {
            queue: RedisStreamBroker(
                settings.redis_url,
                queue_name=keys.queue_stream(queue),
                maxlen=settings.queue_maxlen,
            )
            for queue in ("fast", "slow")
        }
        for broker in brokers.values():
            await broker.startup()
            stack.push_async_callback(broker.shutdown)
        storage = LocalStorage(settings.storage_dir)
        jobs = [
            dispatch_job(redis, storage, brokers),
            batches_job(redis, brokers["fast"]),
            recover_job(redis),
            cleanup_job(redis, storage),
            reconcile_job(redis, storage),
        ]
        holder = holder_id()
        logger.info(f"Scheduler {holder} started")
        await loop.run(redis, jobs=jobs, holder=holder, stop=stop, settings=settings)


def run() -> None:
    """Start the scheduler and run until SIGTERM or SIGINT."""
    configure_logging(settings.log_level, fmt=settings.log_format, service=Service.SCHEDULER)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main())
