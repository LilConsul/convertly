"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Header, Query, Response

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    InvalidOptionsHttpError,
    InvalidPageTokenHttpError,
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
    conversions_page_href,
)
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.infra.records import ConversionStatus  # noqa: TC001 - read by FastAPI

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


@router.get(
    "",
    responses=error_responses(
        InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError
    ),
)
async def list_conversions(  # noqa: PLR0913 - the dependencies plus the query parameters
    session: OptionalSessionDep,
    redis: RedisDep,
    *,
    limit: Annotated[int, Query(ge=1, le=100, description="The most items per page.")] = 20,
    status: Annotated[
        list[ConversionStatus] | None,
        Query(description="Only conversions with one of these statuses; may repeat."),
    ] = None,
    target: Annotated[
        list[str] | None,
        Query(description='Only conversions to one of these formats, e.g. "webp"; may repeat.'),
    ] = None,
    start: Annotated[
        str | None,
        Query(description="Where the page starts: the token in a `next` link. None: the first."),
    ] = None,
) -> ConversionListOut:
    """A page of this session's conversions, newest first. Empty without a session.

    Follow `next` for the following page; it keeps the filters and `limit`.
    """
    statuses, targets = frozenset(status or ()), frozenset(target or ())
    records, next_start = await service.list_owned(
        redis, session, limit=limit, statuses=statuses, targets=targets, start=start
    )
    return ConversionListOut(
        items=[ConversionOut.of(r) for r in records],
        limit=limit,
        first=conversions_page_href(limit=limit, statuses=statuses, targets=targets),
        next=None
        if next_start is None
        else conversions_page_href(
            limit=limit, statuses=statuses, targets=targets, start=next_start
        ),
    )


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
