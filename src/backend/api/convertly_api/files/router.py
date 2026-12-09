"""Files: streaming upload, metadata, download and delete. Private to their session."""

from typing import Any, Final

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import ErrorResponseOut
from convertly_api.files import service
from convertly_api.files.schemas import FileOut, file_href
from convertly_api.files.uploads import check_declared_size, receive_upload
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.settings import settings

router = APIRouter(prefix="/files", tags=["files"])

_ERRORS: Final[dict[int | str, dict[str, Any]]] = {
    404: {"model": ErrorResponseOut, "description": "No such file in this session"},
    401: {"model": ErrorResponseOut, "description": "Session expired or invalid"},
}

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


@router.post(
    "",
    status_code=201,
    openapi_extra=_UPLOAD_BODY,
    responses={
        200: {"model": FileOut, "description": "This session already has this content"},
        400: {"model": ErrorResponseOut, "description": "Malformed body or no `file` part"},
        401: _ERRORS[401],
        413: {"model": ErrorResponseOut, "description": "Larger than the upload limit"},
        415: {"model": ErrorResponseOut, "description": "Not a file Convertly can read"},
    },
)
async def upload_file(
    request: Request, response: Response, session: SessionDep, redis: RedisDep, storage: StorageDep
) -> FileOut:
    """Upload a file (``multipart/form-data``, part ``file``), streamed to storage.

    The format is detected from the content. The same content uploaded again by this session
    returns the existing file with ``200`` instead of ``201``.
    """
    check_declared_size(request, settings.max_upload_size)
    upload = await receive_upload(request, storage, settings.max_upload_size)
    record, created = await service.store_upload(redis, storage, upload, owner=session.owner)
    response.status_code = 201 if created else 200
    response.headers["Location"] = file_href(record.id)
    return FileOut.of(record)


@router.get("/{file_id}", responses=_ERRORS)
async def get_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> FileOut:
    """A file's metadata."""
    return FileOut.of(await service.owned_file(redis, file_id, session))


@router.get(
    "/{file_id}/content",
    response_class=FileResponse,
    responses={200: {"content": {"application/octet-stream": {}}}, **_ERRORS},
)
async def download_file(
    file_id: str, session: OptionalSessionDep, redis: RedisDep, storage: StorageDep
) -> FileResponse:
    """Download a file. Always an attachment, never rendered by the browser."""
    record = await service.owned_file(redis, file_id, session)
    found = await service.download(storage, record)
    return FileResponse(
        found.path,
        media_type=found.media_type,
        filename=found.filename,
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete(
    "/{file_id}",
    status_code=204,
    responses={
        **_ERRORS,
        409: {"model": ErrorResponseOut, "description": "A conversion still uses the file"},
    },
)
async def delete_file(file_id: str, session: OptionalSessionDep, redis: RedisDep) -> None:
    """Delete a file. A file a queued or running conversion uses cannot be deleted yet."""
    await service.delete(redis, await service.owned_file(redis, file_id, session))
