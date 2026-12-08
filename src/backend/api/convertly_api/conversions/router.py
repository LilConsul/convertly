"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from typing import Annotated, Any, Final

from fastapi import APIRouter, Header, Response

from convertly_api.common.dependencies import RedisDep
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
        400: {
            "model": ErrorResponseOut,
            "description": "Invalid target, options or Idempotency-Key",
        },
        **_ERRORS,
        409: {
            "model": ErrorResponseOut,
            "description": (
                "`idempotency_key_reused`: the key was used with another body; "
                "`request_in_progress`: the key's first request is still running"
            ),
        },
        501: {"model": ErrorResponseOut, "description": "No live worker can run this converter"},
        503: {"model": ErrorResponseOut, "description": "Redis unavailable; see Retry-After"},
    },
)
async def create_conversion(
    *,
    body: ConversionIn,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            description=(
                "1 to 255 printable ASCII characters. A retry with the same key and body returns "
                "the original conversion (same `Location`) instead of queuing another; keys are "
                "per session and kept 24 hours."
            ),
        ),
    ] = None,
) -> ConversionOut:
    """Queue a conversion of an uploaded file. Poll ``Location`` for its status."""
    record = await service.submit(redis, body, owner=session.owner, idempotency_key=idempotency_key)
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


@router.delete(
    "/{conversion_id}",
    responses={
        202: {"model": ConversionOut, "description": "Cancel requested; the worker stops it soon"},
        **_ERRORS,
    },
)
async def cancel_conversion(
    conversion_id: str, response: Response, session: OptionalSessionDep, redis: RedisDep
) -> ConversionOut:
    """Cancel a conversion.

    ``200`` with the conversion when it is cancelled now (it was queued) or had already
    finished (left unchanged, its result kept). ``202`` when it is running: the cancel is
    requested (`cancel_requested`), and polling shows it ``cancelled`` once its worker stops.
    """
    record, requested = await service.cancel(redis, conversion_id, session)
    if requested:
        response.status_code = 202
        response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return ConversionOut.of(record)
