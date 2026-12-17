"""Batches: many conversions in one request, with combined status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse

from convertly_api.batches import service
from convertly_api.batches.archive import stream_zip
from convertly_api.batches.openapi import (
    ARCHIVE_ERRORS,
    ARCHIVE_RESPONSE,
    BATCH_ERRORS,
    ITEMS_ERRORS,
    LIST_ERRORS,
    SUBMIT_ERRORS,
)
from convertly_api.batches.schemas import (
    FIRST_PAGE,
    BatchIn,
    BatchItemsOut,
    BatchListOut,
    BatchOut,
    BatchSummaryOut,
    batch_href,
)
from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import error_responses
from convertly_api.common.pagination import PageQuery, PageStart
from convertly_api.conversions.openapi import IdempotencyKeyHeader
from convertly_api.conversions.schemas import ConversionOut
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep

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

    With `file_ids` or `items`: pairs are planned by the CLI's batch rules: options apply where
    they fit, a pair that needs no conversion or has none is listed in `skipped`, and one no
    worker can run in `failed`, instead of refusing the batch. It is refused only for an option
    no converter has, a value every one rejects (naming ``items[3].options`` for an item's own
    options), or when nothing can be converted. Items beyond the session's free active slots
    wait as ``held`` and start as slots free up.

    With `archive_file_id`: the batch starts as ``unpacking``; the scheduler queues the zip for
    a worker on its next tick, and the batch turns ``in_progress`` (or ``failed``) once the
    worker has unpacked it, its entries planned the same way.

    Either way it is refused when the session already has `max_open_batches` unfinished
    batches.
    """
    record = await service.create(
        redis, submitted, owner=session.owner, idempotency_key=idempotency_key
    )
    view = await service.view(redis, record, limit=FIRST_PAGE)
    response.headers["Location"] = batch_href(record.id)
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return BatchOut.with_items(record, view.summary, view.window)


def _start(query: PageQuery) -> PageStart | None:
    return None if query.start is None else PageStart.decode(query.start)


@router.get("", responses=error_responses(*LIST_ERRORS))
async def list_batches(
    request: Request,
    session: OptionalSessionDep,
    redis: RedisDep,
    query: Annotated[PageQuery, Query()],
) -> BatchListOut:
    """A page of this session's batches, newest first. Empty without a session."""
    window = await service.list_owned(redis, session, start=_start(query), limit=query.limit)
    return BatchListOut.of(
        [BatchSummaryOut.of(batch, summary) for batch, summary in window.items],
        url=request.url,
        limit=query.limit,
        next_start=window.next,
        prev_start=window.prev,
    )


@router.get("/{batch_id}", responses=error_responses(*BATCH_ERRORS))
async def get_batch(batch_id: str, session: OptionalSessionDep, redis: RedisDep) -> BatchOut:
    """A batch's status and counts, with the first page of its items."""
    record = await service.owned_batch(redis, batch_id, session)
    view = await service.view(redis, record, limit=FIRST_PAGE)
    return BatchOut.with_items(record, view.summary, view.window)


@router.get("/{batch_id}/items", responses=error_responses(*ITEMS_ERRORS))
async def list_batch_items(
    batch_id: str,
    request: Request,
    session: OptionalSessionDep,
    redis: RedisDep,
    query: Annotated[PageQuery, Query()],
) -> BatchItemsOut:
    """A page of a batch's items, in submit order."""
    record = await service.owned_batch(redis, batch_id, session)
    view = await service.view(redis, record, start=_start(query), limit=query.limit)
    return BatchItemsOut.of(
        [ConversionOut.of(item, in_batch=record.id) for item in view.window.items],
        url=request.url,
        limit=query.limit,
        next_start=view.window.next,
        prev_start=view.window.prev,
    )


@router.get(
    "/{batch_id}/archive",
    response_class=StreamingResponse,
    responses={**ARCHIVE_RESPONSE, **error_responses(*ARCHIVE_ERRORS)},
)
async def download_batch_archive(
    batch_id: str, session: OptionalSessionDep, redis: RedisDep, storage: StorageDep
) -> StreamingResponse:
    """Every succeeded result of a finished batch as one zip, generated while it is sent.

    Generated on the fly, so it has no `ETag` and does not support `Range`, unlike file
    downloads. Clashing names are numbered like CLI outputs (`a.webp`, `a-1.webp`); results
    that expired are left out.
    """
    record = await service.owned_batch(redis, batch_id, session)
    entries = await service.archive_entries(redis, record)
    return StreamingResponse(
        stream_zip(entries, storage),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{record.id}.zip"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/{batch_id}",
    responses={
        HTTPStatus.ACCEPTED: {
            "model": BatchSummaryOut,
            "description": "Cancel requested; running items stop soon",
        },
        **error_responses(*BATCH_ERRORS),
    },
)
async def cancel_batch(
    batch_id: str, response: Response, session: OptionalSessionDep, redis: RedisDep
) -> BatchSummaryOut:
    """Cancel every item that has not finished; succeeded results stay in the archive.

    ``200`` when nothing runs any more (or the batch had already finished), ``202`` while an
    item is still running: its worker stops it soon, then polling shows the final status.
    """
    record, summary, running = await service.cancel(redis, batch_id, session)
    if running:
        response.status_code = HTTPStatus.ACCEPTED
        response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return BatchSummaryOut.of(record, summary)
