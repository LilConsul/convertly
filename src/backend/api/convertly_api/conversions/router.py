"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Header, Response

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    InvalidOptionsHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    UnsupportedHttpError,
    error_responses,
)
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

_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)


@router.post(
    "",
    status_code=HTTPStatus.ACCEPTED,
    responses=error_responses(
        BatchNotSupportedHttpError,
        UnsupportedHttpError,
        InvalidOptionsHttpError,
        InvalidFieldHttpError,
        SessionExpiredHttpError,
        NotFoundHttpError,
        IdempotencyKeyReusedHttpError,
        RequestInProgressHttpError,
        MissingToolHttpError,
        ServiceUnavailableHttpError,
    ),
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


@router.get("", responses=error_responses(SessionExpiredHttpError))
async def list_conversions(session: OptionalSessionDep, redis: RedisDep) -> ConversionListOut:
    """This session's conversions, newest first (at most 100). Empty without a session."""
    records = await service.list_owned(redis, session)
    return ConversionListOut(items=[ConversionOut.of(r) for r in records])


@router.get("/{conversion_id}", responses=error_responses(*_ERRORS))
async def get_conversion(
    conversion_id: str, session: OptionalSessionDep, redis: RedisDep
) -> ConversionOut:
    """A conversion's status; once it succeeded, `result` links the converted file."""
    return ConversionOut.of(await service.owned_conversion(redis, conversion_id, session))


@router.delete(
    "/{conversion_id}",
    responses={
        HTTPStatus.ACCEPTED: {
            "model": ConversionOut,
            "description": "Cancel requested; the worker stops it soon",
        },
        **error_responses(*_ERRORS),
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
        response.status_code = HTTPStatus.ACCEPTED
        response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return ConversionOut.of(record)
