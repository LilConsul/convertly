"""Write the API's OpenAPI schema to ``docs/openapi.json``, and ``docs/error-codes.md``.

Run with ``uv run python -m convertly_api.export_openapi [output]`` from ``src/backend``
(``make api-types`` does this, then regenerates the frontend types). No server is needed: the
schema comes straight from the FastAPI app. The JSON is sorted, indented and ends with a newline,
so regenerating without API changes produces no diff.

While the app is imported and the schema built, ``datetime.now()`` and ``uuid4()`` return fixed
values, so defaults and examples computed at runtime do not change the file between runs.
"""

import datetime as dt
import json
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Self, override
from unittest import mock

from convertly_core.settings import PROJECT_ROOT

if TYPE_CHECKING:
    from pydantic import GetCoreSchemaHandler
    from pydantic_core import CoreSchema

DEFAULT_OUTPUT = PROJECT_ROOT / "docs" / "openapi.json"
ERROR_DOCS_NAME = "error-codes.md"


_REAL_DATETIME = dt.datetime


class _FixedDatetime(dt.datetime):
    """``datetime`` whose ``now()`` is fixed; pydantic treats it as a plain ``datetime``."""

    @override
    @classmethod
    def now(cls, tz: dt.tzinfo | None = None) -> Self:
        return cls(2024, 6, 1, tzinfo=tz)

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source: object, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        return handler.generate_schema(_REAL_DATETIME)


def render() -> str:
    """The schema as stable, pretty-printed JSON."""
    with (
        mock.patch.object(dt, "datetime", _FixedDatetime),
        mock.patch.object(uuid, "uuid4", return_value=uuid.UUID(int=0)),
    ):
        from convertly_api.main import app  # imported after patching

        schema = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> None:
    """Write the schema to `argv[0]` (default ``docs/openapi.json``) and the error codes.

    The error-codes page, ``error-codes.md``, goes next to the schema.
    """
    args = sys.argv[1:] if argv is None else argv
    output = Path(args[0]) if args else DEFAULT_OUTPUT
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(), encoding="utf-8", newline="\n")
    from convertly_api.error_docs import render as render_error_docs  # after `render` patched

    (output.parent / ERROR_DOCS_NAME).write_text(
        render_error_docs(), encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
