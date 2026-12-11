"""Share links: a session shares a result; anyone with the link downloads it, without a session."""

from http import HTTPStatus
from typing import Final

from fastapi import APIRouter, Response
from fastapi.responses import FileResponse

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import error_responses
from convertly_api.files.openapi import DOWNLOAD_PARAMETERS, IfNoneMatchHeader
from convertly_api.files.responses import file_response
from convertly_api.sessions.dependencies import SessionDep
from convertly_api.shares import service
from convertly_api.shares.openapi import SHARE_ERRORS, SHARED_DOWNLOAD_RESPONSES, SHARED_ERRORS
from convertly_api.shares.schemas import ShareIn, ShareOut

router = APIRouter(tags=["shares"])

_SHARED_HEADERS: Final = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


@router.post(
    "/conversions/{conversion_id}/share",
    status_code=HTTPStatus.CREATED,
    responses=error_responses(*SHARE_ERRORS),
)
async def share_conversion(
    conversion_id: str,
    session: SessionDep,
    redis: RedisDep,
    body: ShareIn | None = None,
) -> ShareOut:
    """Make a link anyone can download this conversion's result from, until it expires.

    Only a `succeeded` conversion has a result to share (else ``409``). The link lives
    `ttl_seconds`, never longer than the result; it cannot be revoked, but deleting the result
    ends it. Without a body the link lives `SHARE_LINK_TTL_SECONDS`.
    """
    ttl = (body or ShareIn()).ttl_seconds
    return await service.share(redis, session, conversion_id, ttl)


@router.get(
    "/shared/{token}",
    response_class=FileResponse,
    openapi_extra=DOWNLOAD_PARAMETERS,
    responses={**SHARED_DOWNLOAD_RESPONSES, **error_responses(*SHARED_ERRORS)},
)
async def download_shared(
    token: str,
    redis: RedisDep,
    storage: StorageDep,
    *,
    if_none_match: IfNoneMatchHeader = None,
) -> Response:
    """Download a shared result. No session: never reads or sets the session cookie.

    Like `GET /files/{file_id}/content` (attachment, `ETag`, ``304``, Range), but never cached
    and never sent as a referrer. A forged, expired or dead link is ``404``.
    """
    found = await service.open_shared(redis, storage, token)
    return file_response(found, if_none_match=if_none_match, extra=_SHARED_HEADERS)
