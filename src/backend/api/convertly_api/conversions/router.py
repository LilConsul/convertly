"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request, Response

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import error_responses
from convertly_api.conversions import body, service
from convertly_api.conversions.openapi import (
    CONVERSION_ERRORS,
    LIST_ERRORS,
    SUBMIT_BODY,
    SUBMIT_ERRORS,
    ContentDigestHeader,
    IdempotencyKeyHeader,
)
from convertly_api.conversions.schemas import (
    ConversionListOut,
    ConversionListQuery,
    ConversionOut,
    conversion_href,
)
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep

router = APIRouter(prefix="/conversions", tags=["conversions"])

POLL_AFTER_SECONDS: Final = 1


@router.post(
    "",
    status_code=HTTPStatus.ACCEPTED,
    openapi_extra=SUBMIT_BODY,
    responses=error_responses(*SUBMIT_ERRORS),
)
async def create_conversion(  # noqa: PLR0913 - the dependencies plus the optional headers
    *,
    request: Request,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    storage: StorageDep,
    idempotency_key: IdempotencyKeyHeader = None,
    content_digest: ContentDigestHeader = None,
) -> ConversionOut:
    """Queue a conversion. Poll ``Location`` for its status.

    Send JSON (`ConversionIn`) to convert a file uploaded before, or ``multipart/form-data``
    with the file itself (part ``file``) plus ``targets`` and ``options``: the file is stored
    as by ``POST /files`` (or matched to this session's file with the same content), then
    submitted. The file stays when the submit fails; ``GET /files?sha256=`` finds it again.
    """
    kind = body.media_type(request)
    if kind == body.MULTIPART:
        # The headers are checked before the body is read, so a bad one stores nothing.
        if idempotency_key is not None:
            service.check_idempotency_key(idempotency_key)
        upload = await body.receive_one_shot(request, storage, content_digest=content_digest)
        record = await service.submit_upload(
            redis, storage, upload, owner=session.owner, idempotency_key=idempotency_key
        )
    else:
        submitted = await body.json_body(request, kind)
        record = await service.submit(
            redis, submitted, owner=session.owner, idempotency_key=idempotency_key
        )
    response.headers["Location"] = conversion_href(record.id)
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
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
