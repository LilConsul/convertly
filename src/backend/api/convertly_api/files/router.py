"""Files: streaming upload, metadata, download and delete. Private to their session."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import FileResponse

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import (
    DigestMismatchHttpError,
    FileInUseHttpError,
    InputTooLargeHttpError,
    InvalidDigestHttpError,
    InvalidInputHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    NotFoundHttpError,
    SessionExpiredHttpError,
    StorageUnavailableHttpError,
    error_responses,
)
from convertly_api.files import service
from convertly_api.files.digest import parse_content_digest
from convertly_api.files.schemas import FileListOut, FileOut, file_href
from convertly_api.files.uploads import check_declared_size, receive_upload
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.settings import settings

router = APIRouter(prefix="/files", tags=["files"])

_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

_UPLOAD_BODY: Final = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}

# The body is the file itself, served as its format's MIME type (octet-stream when unknown).
_DOWNLOAD_BODY: Final = {
    "description": "The file's bytes, as an attachment",
    "content": {"*/*": {"schema": {"type": "string", "format": "binary"}}},
}


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    openapi_extra=_UPLOAD_BODY,
    responses={
        HTTPStatus.OK: {"model": FileOut, "description": "This session already has this content"},
        **error_responses(
            MalformedBodyHttpError,
            MissingFilePartHttpError,
            InvalidDigestHttpError,
            DigestMismatchHttpError,
            SessionExpiredHttpError,
            InputTooLargeHttpError,
            InvalidInputHttpError,
            StorageUnavailableHttpError,
        ),
    },
)
async def upload_file(  # noqa: PLR0913 - the dependencies plus the optional header
    request: Request,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    storage: StorageDep,
    *,
    content_digest: Annotated[
        str | None,
        Header(
            alias="Content-Digest",
            description=(
                "Optional RFC 9530 digest of the file's bytes (not of the multipart body), "
                "e.g. `sha-256=:<base64>:`. Only `sha-256` is checked; a file that does not "
                "match is refused with `digest_mismatch`."
            ),
        ),
    ] = None,
) -> FileOut:
    """Upload a file (``multipart/form-data``, part ``file``), streamed to storage.

    The format is detected from the content. The same content uploaded again by this session
    returns the existing file with ``200`` instead of ``201``.
    """
    expected_sha256 = parse_content_digest(content_digest)
    check_declared_size(request, settings.max_upload_size)
    upload = await receive_upload(
        request, storage, settings.max_upload_size, expected_sha256=expected_sha256
    )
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


@router.get("/{file_id}", responses=error_responses(*_ERRORS))
async def get_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> FileOut:
    """A file's metadata."""
    return FileOut.of(await service.owned_file(redis, file_id, session))


@router.get(
    "/{file_id}/content",
    response_class=FileResponse,
    responses={
        HTTPStatus.OK: _DOWNLOAD_BODY,
        **error_responses(*_ERRORS, StorageUnavailableHttpError),
    },
)
async def download_file(
    file_id: str,
    session: OptionalSessionDep,
    redis: RedisDep,
    storage: StorageDep,
    *,
    if_none_match: Annotated[
        str | None,
        Header(
            alias="If-None-Match",
            description="A cached `ETag` (or `*`); a match answers `304` with no body.",
        ),
    ] = None,
) -> Response:
    """Download a file. Always an attachment, never rendered by the browser.

    The `ETag` is the content hash, so it never changes for a file.
    """
    record = await service.owned_file(redis, file_id, session)
    found = await service.download(storage, record)
    headers = {"ETag": found.etag, "Cache-Control": "private, no-cache"}
    if service.etag_matches(if_none_match, found.etag):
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
    responses=error_responses(*_ERRORS, FileInUseHttpError),
)
async def delete_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> None:
    """Delete a file. A file a queued or running conversion uses cannot be deleted yet."""
    await service.delete(redis, await service.owned_file(redis, file_id, session))
