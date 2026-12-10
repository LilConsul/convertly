"""What the file routes document by hand: FastAPI cannot see it in their signatures.

The upload reads its multipart body itself (to stream it), and the download answers with
Starlette's `FileResponse` (Range, ``206``, ``416``) or a bare ``304``, so their bodies,
statuses and headers are declared here. The header aliases are read by FastAPI at runtime.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, Any, Final

from fastapi import Header

from convertly_api.common.errors import (
    DigestMismatchHttpError,
    InputTooLargeHttpError,
    InvalidDigestHttpError,
    InvalidFieldHttpError,
    InvalidInputHttpError,
    InvalidPageTokenHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    NotFoundHttpError,
    SessionExpiredHttpError,
    StorageFullHttpError,
    StorageQuotaExceededHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.common.openapi import BINARY, header

if TYPE_CHECKING:
    from collections.abc import Mapping

# What every route on one file can answer with.
FILE_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

LIST_ERRORS: Final = (
    InvalidFieldHttpError,
    InvalidPageTokenHttpError,
    SessionExpiredHttpError,
    NotFoundHttpError,
)

UPLOAD_ERRORS: Final = (
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    InvalidDigestHttpError,
    DigestMismatchHttpError,
    SessionExpiredHttpError,
    InputTooLargeHttpError,
    StorageQuotaExceededHttpError,
    InvalidInputHttpError,
    StorageFullHttpError,
    StorageUnavailableHttpError,
)

UPLOAD_BODY: Final = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": BINARY},
                }
            }
        },
    }
}

type ContentDigestHeader = Annotated[
    str | None,
    Header(
        alias="Content-Digest",
        description=(
            "Optional RFC 9530 digest of the file's bytes (not of the multipart body), "
            "e.g. `sha-256=:<base64>:`. Only `sha-256` is checked; a file that does not "
            "match is refused with `digest_mismatch`."
        ),
    ),
]

type IfNoneMatchHeader = Annotated[
    str | None,
    Header(
        alias="If-None-Match",
        description="A cached `ETag` (or `*`); a match answers `304` with no body.",
    ),
]

_FILE_HEADERS: Final = {
    "ETag": header('The content hash, quoted: `"<sha256>"`. It never changes for a file.'),
    "Accept-Ranges": header("Always `bytes`."),
    "Content-Disposition": header("`attachment; filename=...`: never rendered by the browser."),
}


def download_responses(
    *, cache_control: str, extra: Mapping[str, dict[str, object]] | None = None
) -> dict[int | str, dict[str, Any]]:
    """The documented answers of a download: the file, a part of it, ``304`` or ``416``.

    `cache_control` describes its `Cache-Control` header; `extra` adds headers that every
    answer but the ``416`` carries.
    """
    sent = {"Cache-Control": header(cache_control), **(extra or {})}
    file_headers = {**_FILE_HEADERS, **sent}
    # The body is the file itself, served as its format's MIME type (octet-stream when unknown).
    return {
        HTTPStatus.OK: {
            "description": "The file's bytes, as an attachment",
            "headers": file_headers,
            "content": {"*/*": {"schema": BINARY}},
        },
        HTTPStatus.PARTIAL_CONTENT: {
            "description": "The part of the file `Range` asked for",
            "headers": {
                **file_headers,
                "Content-Range": header("`bytes <first>-<last>/<size>`."),
            },
            "content": {"*/*": {"schema": BINARY}},
        },
        HTTPStatus.NOT_MODIFIED: {
            "description": "`If-None-Match` matches the file's `ETag`; no body",
            "headers": {"ETag": _FILE_HEADERS["ETag"], **sent},
        },
        # Starlette answers this itself: no error body, just the size in `Content-Range`.
        HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE: {
            "description": "`Range` lies outside the file; no body",
            "headers": {"Content-Range": header("`bytes */<size>`.")},
            "content": {"text/plain": {"schema": {"type": "string", "maxLength": 0}}},
        },
    }


DOWNLOAD_RESPONSES: Final = download_responses(
    cache_control="`private, no-cache`: cache it, but always revalidate."
)

# Starlette's `FileResponse` reads `Range` itself, so it is no parameter of the route.
DOWNLOAD_PARAMETERS: Final = {
    "parameters": [
        {
            "name": "Range",
            "in": "header",
            "required": False,
            "description": "A single byte range, e.g. `bytes=0-99`; answered with `206`.",
            "schema": {"type": "string"},
        }
    ]
}
