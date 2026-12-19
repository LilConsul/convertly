"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request, Response

from convertly_api.batches import service as batches
from convertly_api.batches.schemas import FIRST_PAGE, BatchOut, batch_href
from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import error_responses
from convertly_api.conversions import service
from convertly_api.conversions.openapi import (
    CONVERSION_ERRORS,
    LIST_ERRORS,
    SUBMIT_ERRORS,
    IdempotencyKeyHeader,
)
from convertly_api.conversions.schemas import (
    ConversionIn,
    ConversionListOut,
    ConversionListQuery,
    ConversionOut,
    conversion_href,
)
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep

router = APIRouter(prefix="/conversions", tags=["conversions"])

POLL_AFTER_SECONDS: Final = 1


@router.post("", status_code=HTTPStatus.ACCEPTED, responses=error_responses(*SUBMIT_ERRORS))
async def create_conversion(
    submitted: ConversionIn,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> ConversionOut | BatchOut:
    """Queue a conversion of a file uploaded before with ``POST /files``. Poll ``Location``.

    With one target the answer is the conversion. With several it is a batch (one item per
    target, the same as ``POST /batches``), and ``Location`` is the batch.
    """
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    if len(submitted.targets) > 1:
        batch = await batches.create_for_targets(
            redis, submitted, owner=session.owner, idempotency_key=idempotency_key
        )
        view = await batches.view(redis, batch, limit=FIRST_PAGE)
        response.headers["Location"] = batch_href(batch.id)
        return BatchOut.with_items(batch, view.summary, view.window)
    record = await service.submit(
        redis, submitted, owner=session.owner, idempotency_key=idempotency_key
    )
    response.headers["Location"] = conversion_href(record.id)
    return ConversionOut.of(record)


@router.get("", responses=error_responses(*LIST_ERRORS))
async def list_conversions(
    request: Request,
    session: OptionalSessionDep,
    redis: RedisDep,
    query: Annotated[ConversionListQuery, Query()],
) -> ConversionListOut:
    """A page of this session's conversions, newest first. Empty without a session.

    Follow `next` and `prev` to move between pages; they keep the filters and `limit`.
    """
    window = await service.list_owned(redis, session, query)
    return ConversionListOut.of(
        [ConversionOut.of(r) for r in window.items],
        url=request.url,
        limit=query.limit,
        next_start=window.next,
        prev_start=window.prev,
    )


@router.get("/{conversion_id}", responses=error_responses(*CONVERSION_ERRORS))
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
        **error_responses(*CONVERSION_ERRORS),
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
