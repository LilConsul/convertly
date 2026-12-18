"""What the conversion routes document by hand: their errors and header descriptions.

The header aliases are read by FastAPI at runtime.
"""

from typing import Annotated, Final

from fastapi import Header

from convertly_api.common.errors import (
    ActiveConversionsLimitHttpError,
    BatchNotSupportedHttpError,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    InvalidOptionsHttpError,
    InvalidPageTokenHttpError,
    MissingFieldHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    UnsupportedHttpError,
)

# What every route on one conversion can answer with.
CONVERSION_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)

LIST_ERRORS: Final = (InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError)

SUBMIT_ERRORS: Final = (
    BatchNotSupportedHttpError,
    UnsupportedHttpError,
    InvalidOptionsHttpError,
    MissingFieldHttpError,
    InvalidFieldHttpError,
    SessionExpiredHttpError,
    NotFoundHttpError,
    IdempotencyKeyReusedHttpError,
    RequestInProgressHttpError,
    ActiveConversionsLimitHttpError,
    MissingToolHttpError,
    ServiceUnavailableHttpError,
)

type IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "1 to 255 printable ASCII characters. A retry with the same key and public request "
            "fields returns the original submission (same `Location`). Use a new key to try a "
            "different password. Keys are per session and kept 24 hours."
        ),
    ),
]
