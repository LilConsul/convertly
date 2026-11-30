"""Write the API's OpenAPI schema to ``docs/openapi.json``.

Run with ``uv run python -m convertly_api.export_openapi [output]`` from ``src/backend``
(``make api-types`` does this, then regenerates the frontend types). No server is needed: the
schema comes straight from the FastAPI app. The JSON is sorted, indented and ends with a newline,
so regenerating without API changes produces no diff.

The output is deterministic even when models carry values computed at import time: UUIDs and
ISO dates/timestamps inside ``default``, ``example`` and ``examples`` are replaced with fixed
placeholders (see ``normalize``). Otherwise ``default=uuid4()`` or ``datetime.now()`` would change
the committed file on every export and fail the CI freshness check.

It is also idempotent: ``normalize`` maps placeholders to themselves, and ``main`` leaves the file
untouched (content and mtime) when the schema has not changed, so hooks and file watchers stay quiet.
"""

import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_api.main import app as default_app
from convertly_core.settings import PROJECT_ROOT

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi import FastAPI

DEFAULT_OUTPUT = PROJECT_ROOT / "docs" / "openapi.json"

UUID_PLACEHOLDER = "00000000-0000-0000-0000-000000000000"
DATETIME_PLACEHOLDER = "1970-01-01T00:00:00Z"
DATE_PLACEHOLDER = "1970-01-01"

# Schema keys whose values are data (and may be generated per process), not structure.
_VALUE_KEYS = frozenset({"default", "example", "examples"})
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?", re.IGNORECASE
)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Each placeholder matches its own pattern, so normalizing twice changes nothing.
_PLACEHOLDERS = (
    (_UUID, UUID_PLACEHOLDER),
    (_DATETIME, DATETIME_PLACEHOLDER),
    (_DATE, DATE_PLACEHOLDER),
)


def _stable_value(value: object) -> object:
    """Replace UUID and date/time strings anywhere inside a default/example value."""
    match value:
        case str():
            return next((fixed for rx, fixed in _PLACEHOLDERS if rx.fullmatch(value)), value)
        case list():
            return [_stable_value(item) for item in value]
        case dict():
            return {key: _stable_value(item) for key, item in value.items()}
        case _:
            return value


def _normalize_node(node: object) -> object:
    match node:
        case list():
            return [_normalize_node(item) for item in node]
        case dict():
            return {
                key: _stable_value(value) if key in _VALUE_KEYS else _normalize_node(value)
                for key, value in node.items()
            }
        case _:
            return node


def normalize(schema: Mapping[str, object]) -> dict[str, object]:
    """Return ``schema`` with per-process values in defaults and examples made fixed."""
    return {
        key: _stable_value(value) if key in _VALUE_KEYS else _normalize_node(value)
        for key, value in schema.items()
    }


def render(app: FastAPI = default_app) -> str:
    """The schema as stable, pretty-printed JSON."""
    schema = normalize(app.openapi())
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    output = Path(args[0]) if args else DEFAULT_OUTPUT
    text = render()
    if output.is_file() and output.read_text(encoding="utf-8") == text:
        return  # unchanged: keep the file (and its mtime) as is
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
