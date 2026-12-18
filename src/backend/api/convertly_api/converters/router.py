"""Public reads of the converters. They never need or set a session."""

from fastapi import APIRouter

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import (
    NotFoundHttpError,
    ServiceUnavailableHttpError,
    error_responses,
)
from convertly_api.converters import service
from convertly_api.converters.schemas import (  # noqa: TC001 - read by FastAPI
    ConverterDetailOut,
    ConvertersOut,
)

router = APIRouter(tags=["converters"])


@router.get("/converters", responses=error_responses(ServiceUnavailableHttpError))
async def list_converters(redis: RedisDep) -> ConvertersOut:
    """Every converter in registration order, `available` when a live worker can run it."""
    return await service.list_converters(redis)


@router.get(
    "/converters/{name}",
    responses=error_responses(NotFoundHttpError, ServiceUnavailableHttpError),
)
async def get_converter(redis: RedisDep, name: str) -> ConverterDetailOut:
    """One converter, with the JSON schema of its options."""
    return await service.get_converter(redis, name)
