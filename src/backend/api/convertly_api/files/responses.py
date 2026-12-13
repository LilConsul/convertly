"""The response of a file download, shared by the owner's route and the share-link route."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi import Response
from fastapi.responses import FileResponse

from convertly_api.common.http import etag_matches

if TYPE_CHECKING:
    from collections.abc import Mapping

    from convertly_api.files.service import Download


def file_response(
    found: Download, *, if_none_match: str | None, extra: Mapping[str, str]
) -> Response:
    """`found` as an attachment that is never sniffed, or a bare ``304`` when the tag matches.

    The `ETag` is the content hash; `Cache-Control` is ``private, no-cache`` unless `extra`
    says otherwise. `extra` goes on both answers. Starlette's `FileResponse` handles `Range`.
    """
    headers = {"ETag": found.etag, "Cache-Control": "private, no-cache", **extra}
    if etag_matches(if_none_match, found.etag):
        return Response(status_code=HTTPStatus.NOT_MODIFIED, headers=headers)
    return FileResponse(
        found.path,
        media_type=found.media_type,
        filename=found.filename,
        content_disposition_type="attachment",
        headers={**headers, "X-Content-Type-Options": "nosniff"},
    )
