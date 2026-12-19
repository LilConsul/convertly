"""What the conversion routes document by hand: their errors and header descriptions.

The header aliases are read by FastAPI at runtime.
"""

from typing import Annotated, Final

from fastapi import Header

from convertly_api.common.errors import (
    ActiveConversionsLimitHttpError,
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

# What every route on one conversion can answer with.
CONVERSION_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

LIST_ERRORS: Final = (InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError)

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
    ActiveConversionsLimitHttpError,
    # Several targets make a batch: its own limits apply.
    OpenBatchesLimitHttpError,
    MissingToolHttpError,
    ServiceUnavailableHttpError,
)

type IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "1 to 255 printable ASCII characters. A retry with the same key and body returns "
            "the original submission (same `Location`). Keys are per session and kept 24 hours. "
            "A missing or expired upload returns 404 even on retry. "
            "Conversions and batches using credentials ignore this header. Each retry creates a new submission. "
            "Option validation runs first, so invalid options can return 400 before a key conflict returns 409."
        ),
    ),
]
