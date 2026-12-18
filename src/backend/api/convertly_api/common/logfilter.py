"""uvicorn's access log: share tokens masked, probes dropped, request fields for JSON lines.

A share link's token is as good as the file, so it never reaches the log.

A scrape of ``/metrics`` or a health probe every few seconds would drown the access log, so their
lines are dropped. `AccessFields` puts a line's client, method, path, version and status on the
record (`convertly_core.infra.logs.HTTP_ATTRIBUTE`), after the mask ran, so the JSON line carries
them as ``http`` and core needs no knowledge of uvicorn.
"""

import logging
import re
from typing import Final, override

from convertly_api.common.urls import API_V1
from convertly_core.infra.logs import HTTP_ATTRIBUTE

ACCESS_LOGGER: Final = "uvicorn.access"

_SHARED_TOKEN: Final = re.compile(r"(/shared/)[^/?#\s]+")
# Paths whose access lines are dropped: Prometheus and the container health checks poll them.
PROBE_PATHS: Final = frozenset({"/metrics", f"{API_V1}/health"})
# A uvicorn access record's arguments, in order.
ACCESS_FIELDS: Final = ("client", "method", "path", "version", "status")
_PATH_ARG: Final = ACCESS_FIELDS.index("path")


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


class DropProbes(logging.Filter):
    """Drop the access lines of `PROBE_PATHS` (their query string ignored)."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) <= _PATH_ARG:
            return True
        path = args[_PATH_ARG]
        return not isinstance(path, str) or path.split("?", 1)[0] not in PROBE_PATHS


class AccessFields(logging.Filter):
    """Put the access line's fields on the record as ``http``, for the JSON formatter."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == len(ACCESS_FIELDS):
            setattr(record, HTTP_ATTRIBUTE, dict(zip(ACCESS_FIELDS, args, strict=True)))
        return True


def install() -> None:
    """Put the filters on uvicorn's access logger once (it keeps them across `dictConfig`).

    They run in this order: probes dropped, tokens masked, then the fields taken.
    """
    access = logging.getLogger(ACCESS_LOGGER)
    for kind in (DropProbes, MaskSharedTokens, AccessFields):
        if not any(isinstance(f, kind) for f in access.filters):
            access.addFilter(kind())
