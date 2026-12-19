"""Read the queues' live state from core (`convertly_core.infra.queues`); no keys of its own."""

from typing import TYPE_CHECKING

from convertly_api.queue.schemas import QueuesOut, QueueStateOut
from convertly_core.infra.queues import read_queues

if TYPE_CHECKING:
    from redis.asyncio import Redis


async def queues(redis: Redis) -> QueuesOut:
    return QueuesOut(queues=[QueueStateOut.of(state) for state in await read_queues(redis)])
