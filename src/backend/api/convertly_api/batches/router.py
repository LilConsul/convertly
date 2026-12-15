"""Batches: many conversions in one request, with combined status. Never converts."""

from http import HTTPStatus
from typing import Final

from fastapi import APIRouter, Response

from convertly_api.batches import service
from convertly_api.batches.openapi import SUBMIT_ERRORS
from convertly_api.batches.schemas import FIRST_PAGE, BatchIn, BatchOut, batch_href
from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import error_responses
from convertly_api.conversions.openapi import IdempotencyKeyHeader
from convertly_api.sessions.dependencies import SessionDep

router = APIRouter(prefix="/batches", tags=["batches"])

POLL_AFTER_SECONDS: Final = 1


@router.post("", status_code=HTTPStatus.ACCEPTED, responses=error_responses(*SUBMIT_ERRORS))
async def create_batch(
    submitted: BatchIn,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    idempotency_key: IdempotencyKeyHeader = None,
) -> BatchOut:
    """Queue a conversion of every (file, target) pair; poll ``Location``.

    Items beyond the session's free active slots wait as ``held`` and start as slots free up.
    An invalid item refuses the whole batch, its error naming the item (``items[3].options``).
    """
    record = await service.create(
        redis, submitted, owner=session.owner, idempotency_key=idempotency_key
    )
    view = await service.view(redis, record, limit=FIRST_PAGE)
    response.headers["Location"] = batch_href(record.id)
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return BatchOut.with_items(record, view.summary, view.window)
