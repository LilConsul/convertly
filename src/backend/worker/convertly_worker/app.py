"""The taskiq broker and task the worker runs (``taskiq worker convertly_worker.app:broker``).

Jobs come from the ``queue:fast`` Redis stream through a consumer group (`RedisStreamBroker`),
acknowledged once the task ends. On startup each worker process opens Redis and storage and
starts its heartbeat; on shutdown it stops the heartbeat and closes Redis.
"""

import asyncio
import contextlib
import logging
import uuid
from typing import Annotated

from pydantic import JsonValue  # noqa: TC002 - taskiq validates task arguments at runtime
from redis.asyncio import Redis
from taskiq import Context, TaskiqDepends, TaskiqEvents, TaskiqState
from taskiq_redis import RedisStreamBroker

from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra import keys
from convertly_core.infra.logs import install_request_id
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import settings
from convertly_worker import heartbeat, tasks

logger = logging.getLogger(__name__)

install_request_id()  # before any log line: the format prints %(request_id)s

broker = RedisStreamBroker(
    settings.redis_url,
    queue_name=keys.QUEUE_FAST,
    consumer_group_name="workers",
    # Read from the start of the stream when the group is first created, so jobs the API
    # queued before any worker started are not skipped ("$", the default, would skip them).
    consumer_id="0",
)


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _startup(state: TaskiqState) -> None:
    worker_id = uuid.uuid4().hex
    state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    state.storage = LocalStorage(settings.storage_dir)
    state.heartbeat = asyncio.create_task(heartbeat.run(state.redis, worker_id, settings=settings))
    logger.info(f"Worker {worker_id} started on {keys.QUEUE_FAST}")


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
    await tasks.process(payload, redis=context.state.redis, storage=context.state.storage)
