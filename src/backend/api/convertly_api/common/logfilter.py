"""Keep share tokens out of the access log: a link's token is as good as the file."""

import logging
import re
from typing import Final, override

ACCESS_LOGGER: Final = "uvicorn.access"

_SHARED_TOKEN: Final = re.compile(r"(/shared/)[^/?#\s]+")


def mask_shared(text: str) -> str:
    """`text` with the path segment after every ``/shared/`` replaced by ``***``."""
    return _SHARED_TOKEN.sub(r"\1***", text)


class MaskSharedTokens(logging.Filter):
    """Replace the token in ``/shared/{token}`` paths of a record's arguments with ``***``."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(mask_shared(a) if isinstance(a, str) else a for a in record.args)
        return True


def install() -> None:
    """Put the filter on uvicorn's access logger once (it keeps it across `dictConfig`)."""
    access = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, MaskSharedTokens) for f in access.filters):
        access.addFilter(MaskSharedTokens())
