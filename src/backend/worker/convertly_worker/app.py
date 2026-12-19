"""The taskiq broker and task the worker runs (``taskiq worker convertly_worker.app:broker``).

Jobs come from the ``queue:{WORKER_QUEUE}`` Redis stream through a consumer group (`RedisStreamBroker`),
acknowledged once the task ends. On startup each worker process opens Redis and storage and
starts its heartbeat; on shutdown it stops the heartbeat and closes Redis.
"""

import asyncio
import contextlib
import logging
import uuid
from typing import Annotated, Final

from pydantic import JsonValue  # noqa: TC002 - taskiq validates task arguments at runtime
from redis.asyncio import Redis
from taskiq import Context, TaskiqDepends, TaskiqEvents, TaskiqState
from taskiq_redis import RedisStreamBroker

from convertly_core.engine.jobs import CONVERT_TASK, UNPACK_TASK
from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.loader import load_at_startup
from convertly_core.infra.logs import Service, install_request_id, use_format
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings, settings
from convertly_worker import heartbeat, tasks, unpack

logger = logging.getLogger(__name__)

install_request_id()  # before any log line: the format prints %(request_id)s


# This process's worker id: its heartbeat key (worker:{id}), the lease holder in conv:{id}.worker
# and its consumer name in the stream's group, so the scheduler can clean up a dead consumer.
WORKER_ID: Final = uuid.uuid4().hex


def make_broker(config: Settings, *, worker_id: str) -> RedisStreamBroker:
    """The broker reading the stream of `config.worker_queue` as consumer `worker_id`."""
    return RedisStreamBroker(
        config.redis_url,
        queue_name=keys.queue_stream(config.served_queue),
        consumer_group_name="workers",
        consumer_name=worker_id,
        # Read from the start of the stream when the group is first created, so jobs the API
        # queued before any worker started are not skipped ("$", the default, would skip them).
        consumer_id="0",
        maxlen=config.queue_maxlen,  # results are acked, never deleted: keep the stream bounded
        # One message per read: a batch (taskiq-redis reads 100) would hold jobs this worker
        # cannot start yet while idle workers wait, and count them as in flight meanwhile.
        xread_count=1,
        # A worker killed while it holds taskiq's `autoclaim:*` lock must not stall the others.
        unacknowledged_lock_timeout=config.autoclaim_lock_seconds,
    )


broker = make_broker(settings, worker_id=WORKER_ID)


def redis_client(config: Settings) -> Redis:
    """A Redis client whose calls give up after `redis_timeout_seconds`."""
    return Redis.from_url(
        config.redis_url,
        decode_responses=True,
        socket_timeout=config.redis_timeout_seconds,
        socket_connect_timeout=config.redis_timeout_seconds,
    )


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _startup(state: TaskiqState) -> None:
    use_format(settings.log_format, Service.WORKER)  # taskiq set logging up in this process
    worker_id = WORKER_ID
    state.worker_id = worker_id  # the heartbeat's id, which holds this worker's leases
    state.redis = redis_client(settings)
    await load_at_startup(state.redis, LIBRARY)  # the functions every task calls
    state.storage = LocalStorage(settings.storage_dir)
    state.heartbeat = asyncio.create_task(heartbeat.run(state.redis, worker_id, settings=settings))
    logger.info(f"Worker {worker_id} started on {keys.queue_stream(settings.served_queue)}")


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _shutdown(state: TaskiqState) -> None:
    state.heartbeat.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await state.heartbeat
    await state.redis.aclose()


@broker.task(task_name=CONVERT_TASK)
async def convert(
    payload: dict[str, JsonValue], context: Annotated[Context, TaskiqDepends()]
) -> None:
    """Run one queued conversion."""
    state = context.state
    await tasks.process(
        payload,
        redis=state.redis,
        storage=state.storage,
        worker_id=state.worker_id,
        broker=context.broker,
    )


@broker.task(task_name=UNPACK_TASK)
async def unpack_zip(
    payload: dict[str, JsonValue], context: Annotated[Context, TaskiqDepends()]
) -> None:
    """Unpack the zip of one batch into its held items."""
    state = context.state
    await unpack.unpack(payload, redis=state.redis, storage=state.storage)
