"""Public reads: health, readiness, limits and formats. They never need or set a session."""

from fastapi import APIRouter

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import ServiceUnavailableHttpError, error_responses
from convertly_api.system import service
from convertly_api.system.schemas import FormatsOut, HealthOut, LimitsOut, ReadyOut

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> HealthOut:
    """Liveness only: the API process answers."""
    return HealthOut(status="ok")


@router.get(
    "/ready",
    responses=error_responses(ServiceUnavailableHttpError),
)
async def ready(redis: RedisDep, storage: StorageDep) -> ReadyOut:
    """Ready to take work: Redis answers, storage is writable and a worker is live."""
    return await service.readiness(redis, storage)


@router.get(
    "/formats",
    responses=error_responses(ServiceUnavailableHttpError),
)
async def formats(redis: RedisDep) -> FormatsOut:
    """Every source format with its targets, and every converter's options.

    A target's `available` says whether a live worker can run it now; `reason` says why not.
    """
    return await service.supported_formats(redis)


@router.get("/limits")
async def limits() -> LimitsOut:
    """Limits clients can check before uploading."""
    return service.limits()
