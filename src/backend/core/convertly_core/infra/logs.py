"""Log lines for the API, the worker and the scheduler: request ids, text or JSON.

The API sets `request_id` for each HTTP request and the worker for each job (from
`Job.request_id`), so one id can be followed from the API log to the worker log; the worker also
sets `conversion_id` for the job it runs, and the scheduler sets both while it dispatches one.
Entry points call `configure_logging`; every record then has ``request_id`` and
``conversion_id`` attributes (``-`` outside one) that `LOG_FORMAT` and `JsonFormatter` print.

`JsonFormatter` writes one object per line with a fixed set of fields, never a record's other
attributes, so a value passed as ``extra`` cannot leak into the logs by accident.
"""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Final, Literal, override

type LogFormat = Literal["text", "json"]

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
conversion_id: ContextVar[str | None] = ContextVar("conversion_id", default=None)

LOG_FORMAT: Final = "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"

# uvicorn's access records carry (client, method, path, HTTP version, status) as their arguments.
ACCESS_LOGGER: Final = "uvicorn.access"
_ACCESS_FIELDS: Final = ("client", "method", "path", "version", "status")

_MARKER: Final = "_convertly_request_id"
_NONE: Final = "-"


def install_request_id() -> None:
    """Give every log record ``request_id`` and ``conversion_id``. Safe to call more than once."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, _MARKER, False):
        return

    def factory(*args: object, **kwargs: object) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id.get() or _NONE
        record.conversion_id = conversion_id.get() or _NONE
        return record

    setattr(factory, _MARKER, True)
    logging.setLogRecordFactory(factory)


def _context(record: logging.LogRecord, name: str) -> str | None:
    value = getattr(record, name, None)
    return None if value in {None, _NONE} else str(value)


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, service, ids, traceback, http."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    @override
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": self.service,
            "request_id": _context(record, "request_id"),
            "conversion_id": _context(record, "conversion_id"),
        }
        if isinstance(record.exc_info, tuple) and record.exc_info[0] is not None:
            line["exc_info"] = self.formatException(record.exc_info)
        if record.name == ACCESS_LOGGER:
            access = _access(record)
            if access is not None:
                line["http"] = access
        return json.dumps(line, ensure_ascii=False, default=str)


def _access(record: logging.LogRecord) -> dict[str, object] | None:
    """The fields of a uvicorn access record (after the logger's filters masked them)."""
    args = record.args
    if not isinstance(args, tuple) or len(args) != len(_ACCESS_FIELDS):
        return None
    return dict(zip(_ACCESS_FIELDS, args, strict=True))


def formatter(fmt: LogFormat, service: str) -> logging.Formatter:
    """The formatter for `fmt`: `JsonFormatter`, or `LOG_FORMAT` as text."""
    return JsonFormatter(service) if fmt == "json" else logging.Formatter(LOG_FORMAT)


def configure_logging(level: str, *, fmt: LogFormat = "text", service: str = "convertly") -> None:
    """Configure the root logger of an entry point: `level`, text or JSON lines, request ids.

    Replaces the root's handlers with one on stderr; other loggers (uvicorn's included) keep no
    handlers of their own and propagate to it, so every line has the same format.
    """
    install_request_id()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter(fmt, service))
    logging.basicConfig(level=level, handlers=[handler], force=True)


def use_format(fmt: LogFormat, service: str) -> None:
    """Switch the root's stderr handlers to `fmt`, for a process whose logging a library set up.

    taskiq configures logging in each worker process with a %-format string; the worker calls
    this there. Only plain `logging.StreamHandler`s change, so a test's capture handler is left.
    """
    install_request_id()
    for handler in logging.getLogger().handlers:
        if type(handler) is logging.StreamHandler:
            handler.setFormatter(formatter(fmt, service))
