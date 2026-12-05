"""Conversions: validate, pin the source, queue a job, report status. Never converts here."""

from typing import Any, Final

from fastapi import APIRouter, Response

from convertly_api.common.dependencies import BrokerDep, RedisDep, StorageDep
from convertly_api.common.errors import ErrorResponseOut
from convertly_api.conversions import service
from convertly_api.conversions.schemas import (
    ConversionIn,
    ConversionListOut,
    ConversionOut,
    conversion_href,
)
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep

router = APIRouter(prefix="/conversions", tags=["conversions"])

POLL_AFTER_SECONDS: Final = 1

_ERRORS: Final[dict[int | str, dict[str, Any]]] = {
    401: {"model": ErrorResponseOut, "description": "Session expired or invalid"},
    404: {"model": ErrorResponseOut, "description": "No such conversion in this session"},
}


@router.post(
    "",
    status_code=202,
    responses={
        400: {"model": ErrorResponseOut, "description": "Invalid target or options"},
        **_ERRORS,
        501: {"model": ErrorResponseOut, "description": "Converter not available here"},
        503: {"model": ErrorResponseOut, "description": "Redis unavailable; see Retry-After"},
    },
)
async def create_conversion(  # noqa: PLR0913 - FastAPI dependencies
    *,
    body: ConversionIn,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    storage: StorageDep,
    broker: BrokerDep,
) -> ConversionOut:
    """Queue a conversion of an uploaded file. Poll ``Location`` for its status."""
    record = await service.submit(redis, storage, broker, body, owner=session.owner)
    response.headers["Location"] = conversion_href(record.id)
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return ConversionOut.of(record)


@router.get("", responses={401: _ERRORS[401]})
async def list_conversions(session: OptionalSessionDep, redis: RedisDep) -> ConversionListOut:
    """This session's conversions, newest first (at most 100). Empty without a session."""
    records = await service.list_owned(redis, session)
    return ConversionListOut(items=[ConversionOut.of(r) for r in records])


@router.get("/{conversion_id}", responses=_ERRORS)
async def get_conversion(
    conversion_id: str, session: OptionalSessionDep, redis: RedisDep
) -> ConversionOut:
    """A conversion's status; once it succeeded, `result` links the converted file."""
    return ConversionOut.of(await service.owned_conversion(redis, conversion_id, session))
