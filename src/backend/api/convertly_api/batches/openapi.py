"""What the batch routes document by hand: their errors.

The header aliases are read by FastAPI at runtime.
"""

from typing import Final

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
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    UnsupportedHttpError,
)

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
    ActiveConversionsLimitHttpError,
    MissingToolHttpError,
    ServiceUnavailableHttpError,
)
