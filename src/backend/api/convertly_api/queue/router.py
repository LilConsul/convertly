"""``GET /queue``: public, never needs or sets a session."""

from fastapi import APIRouter

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import ServiceUnavailableHttpError, error_responses
from convertly_api.queue import service
from convertly_api.queue.schemas import QueuesOut

router = APIRouter(tags=["system"])


@router.get(
    "/queue",
    response_model=QueuesOut,
    responses=error_responses(ServiceUnavailableHttpError),
)
async def queue(redis: RedisDep) -> QueuesOut:
    """How busy each queue is: waiting and running jobs, workers, slots and recent timings.

    `estimated_wait_seconds` is a rough guess from the jobs ahead, the slots and the recent
    average run time; it is null while it cannot be told.
    """
    return await service.queues(redis)
