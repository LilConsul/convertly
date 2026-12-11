"""What the share routes document by hand: their errors and the shared download's answers."""

from typing import Final

from convertly_api.common.errors import (
    InvalidFieldHttpError,
    NotFoundHttpError,
    ResultNotReadyHttpError,
    SessionExpiredHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.common.openapi import header
from convertly_api.files.openapi import download_responses

SHARE_ERRORS: Final = (
    InvalidFieldHttpError,
    SessionExpiredHttpError,
    NotFoundHttpError,
    ResultNotReadyHttpError,
)

SHARED_ERRORS: Final = (NotFoundHttpError, StorageUnavailableHttpError)

SHARED_DOWNLOAD_RESPONSES: Final = download_responses(
    cache_control="`private, no-store`: never kept by a cache.",
    extra={"Referrer-Policy": header("`no-referrer`: the link never leaks to another site.")},
)
