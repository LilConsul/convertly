"""Public reads of the converters. They never need or set a session."""

from fastapi import APIRouter, Request, Response

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import (
    NotFoundHttpError,
    ServiceUnavailableHttpError,
    error_responses,
)
from convertly_api.common.http import revalidated
from convertly_api.common.openapi import IF_NONE_MATCH_PARAMETER, NOT_MODIFIED, REVALIDATED
from convertly_api.converters import service
from convertly_api.converters.schemas import (
    ConverterDetailOut,
    ConvertersOut,
)

router = APIRouter(tags=["converters"])


@router.get(
    "/converters",
    response_model=ConvertersOut,
    responses={**error_responses(ServiceUnavailableHttpError), **REVALIDATED, **NOT_MODIFIED},
    openapi_extra=IF_NONE_MATCH_PARAMETER,
)
async def list_converters(request: Request, redis: RedisDep) -> Response:
    """Every converter in registration order, `available` when a live worker can run it.

    The answer has an `ETag`: send it back as `If-None-Match` to get `304` while nothing changed.
    """
    return revalidated(request, await service.list_converters(redis))


@router.get(
    "/converters/{name}",
    response_model=ConverterDetailOut,
    responses={
        **error_responses(NotFoundHttpError, ServiceUnavailableHttpError),
        **REVALIDATED,
        **NOT_MODIFIED,
    },
    openapi_extra=IF_NONE_MATCH_PARAMETER,
)
async def get_converter(request: Request, redis: RedisDep, name: str) -> Response:
    """One converter, with the JSON schema of its options.

    The answer has an `ETag`: send it back as `If-None-Match` to get `304` while nothing changed.
    """
    return revalidated(request, await service.get_converter(redis, name))
