"""``GET /metrics``: Prometheus scrapes it on the internal network; nginx never routes it."""

from fastapi import APIRouter, Request, Response

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import NotFoundHttpError
from convertly_api.metrics import service
from convertly_core.settings import settings

METRICS_PATH = "/metrics"

router = APIRouter()


@router.get(METRICS_PATH, include_in_schema=False)
async def metrics(request: Request, redis: RedisDep, storage: StorageDep) -> Response:
    """Every metric in the Prometheus text format (OpenMetrics when the scraper asks)."""
    if not settings.metrics_enabled:
        raise NotFoundHttpError("Page")
    body, content_type = await service.render(redis, storage, request.headers.get("Accept"))
    return Response(content=body, media_type=content_type)
