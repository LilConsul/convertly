"""Write the API's OpenAPI schema to ``docs/openapi.json``.

Run with ``uv run python -m convertly_api.export_openapi [output]`` from ``src/backend``
(``make api-types`` does this, then regenerates the frontend types). No server is needed: the
schema comes straight from the FastAPI app. The JSON is sorted, indented and ends with a newline,
so regenerating without API changes produces no diff.

The output must be deterministic: never put values computed at import time into the schema
(``default=uuid4()``, ``datetime.now()``, random examples), or the committed file changes on every
export and the CI freshness check fails. ``test_render_is_identical_across_processes`` guards this.
"""

import json
import sys
from pathlib import Path

from convertly_api.main import app
from convertly_core.settings import PROJECT_ROOT

DEFAULT_OUTPUT = PROJECT_ROOT / "docs" / "openapi.json"


def render() -> str:
    """The schema as stable, pretty-printed JSON."""
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    output = Path(args[0]) if args else DEFAULT_OUTPUT
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
