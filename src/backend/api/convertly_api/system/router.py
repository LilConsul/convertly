"""Public reads: health, readiness, limits and formats. They never need or set a session."""

from fastapi import APIRouter

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import ErrorResponseOut
from convertly_api.system import service
from convertly_api.system.schemas import FormatOut, HealthOut, LimitsOut, ReadyOut

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> HealthOut:
    """Liveness only: the API process answers."""
    return HealthOut(status="ok")


@router.get(
    "/ready",
    responses={503: {"model": ErrorResponseOut, "description": "Not ready; see Retry-After"}},
)
async def ready(redis: RedisDep, storage: StorageDep) -> ReadyOut:
    """Ready to take work: Redis answers, storage is writable and a worker is live."""
    return await service.readiness(redis, storage)


@router.get(
    "/formats",
    responses={
        503: {"model": ErrorResponseOut, "description": "Redis unavailable; see Retry-After"}
    },
)
async def formats(redis: RedisDep) -> list[FormatOut]:
    """Every conversion a live worker can run now; empty while no worker is live."""
    return await service.supported_formats(redis)


@router.get("/limits")
async def limits() -> LimitsOut:
    """Limits clients can check before uploading."""
    return service.limits()
