"""What the conversion routes document by hand: FastAPI cannot see it in their signatures.

``POST /conversions`` reads its body itself (JSON or multipart, see `conversions.body`), so
both bodies are declared here; `ConversionIn` reaches the schema's components through
`common.openapi.install`. The header aliases are read by FastAPI at runtime.
"""

from typing import Annotated, Final

from fastapi import Header

from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    DigestMismatchHttpError,
    IdempotencyKeyReusedHttpError,
    InputTooLargeHttpError,
    InvalidDigestHttpError,
    InvalidFieldHttpError,
    InvalidInputHttpError,
    InvalidOptionsHttpError,
    InvalidPageTokenHttpError,
    MalformedBodyHttpError,
    MissingFieldHttpError,
    MissingFilePartHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    StorageUnavailableHttpError,
    UnsupportedContentTypeHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.openapi import BINARY
from convertly_api.files.uploads import TEXT_PART_LIMIT

# What every route on one conversion can answer with.
CONVERSION_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

LIST_ERRORS: Final = (InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError)

SUBMIT_ERRORS: Final = (
    BatchNotSupportedHttpError,
    UnsupportedHttpError,
    InvalidOptionsHttpError,
    MissingFieldHttpError,
    InvalidFieldHttpError,
    UnsupportedContentTypeHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    InvalidDigestHttpError,
    DigestMismatchHttpError,
    SessionExpiredHttpError,
    NotFoundHttpError,
    IdempotencyKeyReusedHttpError,
    RequestInProgressHttpError,
    InputTooLargeHttpError,
    InvalidInputHttpError,
    MissingToolHttpError,
    ServiceUnavailableHttpError,
    StorageUnavailableHttpError,
)

SUBMIT_BODY: Final = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/ConversionIn"}},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "description": "Text parts may come before or after `file`; together they "
                    "are at most 64 KiB. Other parts are ignored.",
                    "required": ["file", "targets"],
                    "properties": {
                        "file": {
                            **BINARY,
                            "description": "The file to convert, stored as by `POST /files`.",
                        },
                        "targets": {
                            "type": "string",
                            "maxLength": TEXT_PART_LIMIT,
                            "description": "One target format, e.g. `webp`, or a JSON array of "
                            'one, e.g. `["webp"]`.',
                        },
                        "options": {
                            "type": "string",
                            "maxLength": TEXT_PART_LIMIT,
                            "description": "Converter options as a JSON object, e.g. "
                            '`{"quality": 80}`.',
                        },
                    },
                },
                "example": {"targets": "webp", "options": '{"quality": 80}'},
            },
        },
    }
}

type IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "1 to 255 printable ASCII characters. A retry with the same key and body returns "
            "the original conversion (same `Location`) instead of queuing another; keys are "
            "per session and kept 24 hours. For a multipart body the file's hash, `targets` "
            "and `options` make the body."
        ),
    ),
]

type ContentDigestHeader = Annotated[
    str | None,
    Header(
        alias="Content-Digest",
        description=(
            "Multipart only. Optional RFC 9530 digest of the file's bytes (not of the "
            "multipart body), e.g. `sha-256=:<base64>:`. Only `sha-256` is checked; a file "
            "that does not match is refused with `digest_mismatch`."
        ),
    ),
]
