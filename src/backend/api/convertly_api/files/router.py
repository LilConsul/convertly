"""Files: streaming upload, metadata, download and delete. Private to their session."""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import (
    FileInUseHttpError,
    SessionExpiredHttpError,
    StorageUnavailableHttpError,
    error_responses,
)
from convertly_api.common.http import etag_matches
from convertly_api.files import service
from convertly_api.files.openapi import (
    DOWNLOAD_PARAMETERS,
    DOWNLOAD_RESPONSES,
    FILE_ERRORS,
    UPLOAD_BODY,
    UPLOAD_ERRORS,
    ContentDigestHeader,
    IfNoneMatchHeader,
)
from convertly_api.files.schemas import FileListOut, FileOut, file_href
from convertly_api.files.uploads import receive_checked_upload
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep

router = APIRouter(prefix="/files", tags=["files"])


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    openapi_extra=UPLOAD_BODY,
    responses={
        HTTPStatus.OK: {"model": FileOut, "description": "This session already has this content"},
        **error_responses(*UPLOAD_ERRORS),
    },
)
async def upload_file(  # noqa: PLR0913 - the dependencies plus the optional header
    request: Request,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    storage: StorageDep,
    *,
    content_digest: ContentDigestHeader = None,
) -> FileOut:
    """Upload a file (``multipart/form-data``, part ``file``), streamed to storage.

    The format is detected from the content. The same content uploaded again by this session
    returns the existing file with ``200`` instead of ``201``.
    """
    upload = await receive_checked_upload(request, storage, content_digest=content_digest)
    record, created = await service.store_upload(redis, storage, upload, owner=session.owner)
    response.status_code = HTTPStatus.CREATED if created else HTTPStatus.OK
    response.headers["Location"] = file_href(record.id)
    return FileOut.of(record)


@router.get("", responses=error_responses(SessionExpiredHttpError))
async def find_files(
    session: OptionalSessionDep,
    redis: RedisDep,
    sha256: Annotated[
        str,
        Query(
            pattern="^[0-9A-Fa-f]{64}$",
            description="Hex SHA-256 of the content; matched case-insensitively.",
        ),
    ],
) -> FileListOut:
    """This session's uploaded files with the given content hash (empty when there are none)."""
    records = await service.find_files(redis, session, sha256)
    return FileListOut(items=[FileOut.of(record) for record in records])


@router.get("/{file_id}", responses=error_responses(*FILE_ERRORS))
async def get_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> FileOut:
    """A file's metadata."""
    return FileOut.of(await service.owned_file(redis, file_id, session))


@router.get(
    "/{file_id}/content",
    response_class=FileResponse,
    openapi_extra=DOWNLOAD_PARAMETERS,
    responses={
        **DOWNLOAD_RESPONSES,
        **error_responses(*FILE_ERRORS, StorageUnavailableHttpError),
    },
)
async def download_file(
    file_id: str,
    session: OptionalSessionDep,
    redis: RedisDep,
    storage: StorageDep,
    *,
    if_none_match: IfNoneMatchHeader = None,
) -> Response:
    """Download a file. Always an attachment, never rendered by the browser.

    The `ETag` is the content hash, so it never changes for a file.
    """
    record = await service.owned_file(redis, file_id, session)
    found = await service.download(storage, record)
    headers = {"ETag": found.etag, "Cache-Control": "private, no-cache"}
    if etag_matches(if_none_match, found.etag):
        return Response(status_code=HTTPStatus.NOT_MODIFIED, headers=headers)
    return FileResponse(
        found.path,
        media_type=found.media_type,
        filename=found.filename,
        content_disposition_type="attachment",
        headers={**headers, "X-Content-Type-Options": "nosniff"},
    )


@router.delete(
    "/{file_id}",
    status_code=HTTPStatus.NO_CONTENT,
    responses=error_responses(*FILE_ERRORS, FileInUseHttpError),
)
async def delete_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> None:
    """Delete a file. A file a queued or running conversion uses cannot be deleted yet."""
    await service.delete(redis, await service.owned_file(redis, file_id, session))
