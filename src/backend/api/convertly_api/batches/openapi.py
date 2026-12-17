"""What the batch routes document by hand: their errors.

The header aliases are read by FastAPI at runtime.
"""

from typing import Final

from convertly_api.common.errors import (
    BatchNotFinishedHttpError,
    BatchTooLargeHttpError,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    InvalidOptionsHttpError,
    InvalidPageTokenHttpError,
    MissingFieldHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    OpenBatchesLimitHttpError,
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.openapi import BINARY, header

# What every route on one batch can answer with.
BATCH_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

LIST_ERRORS: Final = (InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError)

ITEMS_ERRORS: Final = (*BATCH_ERRORS, InvalidFieldHttpError, InvalidPageTokenHttpError)

SUBMIT_ERRORS: Final = (
    BatchTooLargeHttpError,
    UnsupportedHttpError,
    InvalidOptionsHttpError,
    MissingFieldHttpError,
    InvalidFieldHttpError,
    SessionExpiredHttpError,
    NotFoundHttpError,
    IdempotencyKeyReusedHttpError,
    RequestInProgressHttpError,
    # Items over the free active slots are held, never refused; open batches are capped.
    OpenBatchesLimitHttpError,
    MissingToolHttpError,
    ServiceUnavailableHttpError,
)

ARCHIVE_ERRORS: Final = (*BATCH_ERRORS, BatchNotFinishedHttpError)

ARCHIVE_RESPONSE: Final = {
    200: {
        "description": "The zip, streamed. No `ETag`, no `Range`: it is generated on the fly.",
        "content": {"application/zip": {"schema": BINARY}},
        "headers": {"Content-Disposition": header('`attachment; filename="<batch id>.zip"`')},
    }
}
