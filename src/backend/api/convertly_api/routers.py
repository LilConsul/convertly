from fastapi import APIRouter

from convertly_api.schemas import FormatOut, HealthOut, LimitsOut
from convertly_core.framework import registry
from convertly_core.settings import settings

# Every route lives under /api, so the reverse proxy and the Vite dev proxy pass paths through
# unchanged.
api_router = APIRouter(prefix="/api")


@api_router.get("/health")
async def health() -> HealthOut:
    return HealthOut(status="ok")


@api_router.get("/formats")
async def formats() -> list[FormatOut]:
    return [
        FormatOut(source=c.source, target=c.target, converter=c.converter)
        for c in registry.supported()
    ]


@api_router.get("/limits")
async def limits() -> LimitsOut:
    return LimitsOut(
        max_upload_size=settings.max_upload_size,
        file_ttl_seconds=settings.file_ttl_seconds,
    )
