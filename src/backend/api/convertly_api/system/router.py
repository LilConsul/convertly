"""Public reads: health, readiness, limits and formats. They never need or set a session."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import (
    ServiceUnavailableHttpError,
    UnknownFilterValueHttpError,
    error_responses,
)
from convertly_api.common.http import revalidated
from convertly_api.common.openapi import IF_NONE_MATCH_PARAMETER, NOT_MODIFIED, REVALIDATED
from convertly_api.system import service
from convertly_api.system.schemas import FormatsOut, HealthOut, LimitsOut, ReadyOut
from convertly_core.framework.catalog import CatalogFilter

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
    """Ready to take work, otherwise `503` listing every failed check.

    Checks: Redis answers, storage is writable, free space is at least `MIN_FREE_SPACE`, and a
    worker is live on each of the `fast` and `slow` queues. `queues` counts live workers per queue.
    """
    return await service.readiness(redis, storage)


@router.get(
    "/formats",
    response_model=FormatsOut,
    responses={
        **error_responses(UnknownFilterValueHttpError, ServiceUnavailableHttpError),
        **REVALIDATED,
        **NOT_MODIFIED,
    },
    openapi_extra=IF_NONE_MATCH_PARAMETER,
)
async def formats(  # noqa: PLR0913 - one parameter per filter
    request: Request,
    redis: RedisDep,
    *,
    source: Annotated[
        str | None,
        Query(description="Keep only this source format (a name or alias).", examples=["png"]),
    ] = None,
    target: Annotated[
        str | None,
        Query(description="Keep only formats that convert to this one.", examples=["webp"]),
    ] = None,
    group: Annotated[
        str | None,
        Query(description="Keep only source formats of this category.", examples=["image"]),
    ] = None,
    converter: Annotated[
        str | None,
        Query(description="Keep only the targets this converter makes.", examples=["webp"]),
    ] = None,
) -> Response:
    """Every source format with its targets, and every converter's options.

    A target's `available` says whether a live worker can run it now; `reason` says why not.
    The filters combine with AND; a combination that matches nothing gives an empty `formats`.
    The answer has an `ETag`: send it back as `If-None-Match` to get `304` while nothing changed.
    """
    catalog_filter = CatalogFilter(source=source, target=target, group=group, converter=converter)
    return revalidated(request, await service.supported_formats(redis, catalog_filter))


@router.get(
    "/limits",
    response_model=LimitsOut,
    responses={**REVALIDATED, **NOT_MODIFIED},
    openapi_extra=IF_NONE_MATCH_PARAMETER,
)
async def limits(request: Request) -> Response:
    """Limits clients can check before uploading.

    The answer has an `ETag`: send it back as `If-None-Match` to get `304` while nothing changed.
    """
    return revalidated(request, service.limits())
