"""Request ids in log lines, for the API and the worker.

The API sets `request_id` for each HTTP request and the worker for each job (from
`Job.request_id`), so one id can be followed from the API log to the worker log. Entry points
call `configure_logging`; every record then has a ``request_id`` attribute (``-`` outside a
request) that `LOG_FORMAT` prints.
"""

import logging
from contextvars import ContextVar
from typing import Final

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

LOG_FORMAT: Final = "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"

_MARKER: Final = "_convertly_request_id"


def install_request_id() -> None:
    """Give every log record a ``request_id`` attribute. Safe to call more than once."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, _MARKER, False):
        return

    def factory(*args: object, **kwargs: object) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id.get() or "-"
        return record

    setattr(factory, _MARKER, True)
    logging.setLogRecordFactory(factory)


def configure_logging(level: str) -> None:
    """Configure the root logger of an entry point: `level`, `LOG_FORMAT`, request ids."""
    install_request_id()
    logging.basicConfig(level=level, format=LOG_FORMAT, force=True)
