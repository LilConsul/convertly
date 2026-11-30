import json
import os

from convertly_api import export_openapi
from convertly_api.main import app


def test_render_is_sorted_pretty_json_with_trailing_newline():
    text = export_openapi.render()

    assert text.endswith("}\n")
    assert json.loads(text) == app.openapi()
    assert text == json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_render_is_deterministic():
    assert export_openapi.render() == export_openapi.render()


def test_main_writes_lf_only_file(tmp_path):
    output = tmp_path / "nested" / "openapi.json"

    export_openapi.main([str(output)])

    data = output.read_bytes()
    assert b"\r\n" not in data
    assert data.decode("utf-8") == export_openapi.render()


def test_default_output_is_repo_docs():
    assert export_openapi.DEFAULT_OUTPUT.parts[-2:] == ("docs", "openapi.json")


def test_responses_use_named_models():
    schemas = app.openapi()["components"]["schemas"]

    assert set(schemas["HealthOut"]["properties"]) == {"status"}
    assert set(schemas["FormatOut"]["properties"]) == {"source", "target"}
    assert set(schemas["LimitsOut"]["properties"]) == {"max_upload_size", "file_ttl_seconds"}


def test_render_is_identical_across_processes():
    """Two fresh interpreters must export byte-identical schemas.

    Catches values that change per process and would make docs/openapi.json flap: defaults or
    examples computed at import time (uuid4(), datetime.now(), random), and set/hash ordering
    (different PYTHONHASHSEED per run).
    """
    import os
    import subprocess
    import sys

    code = "import sys; from convertly_api.export_openapi import render; sys.stdout.write(render())"
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            check=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONHASHSEED": seed},
            timeout=60,
        ).stdout
        for seed in ("1", "2")
    ]

    assert outputs[0] == outputs[1]


def test_normalize_replaces_uuids_and_timestamps_in_defaults_and_examples():
    schema = {
        "properties": {
            "id": {"type": "string", "default": "3f2b8c1e-9a4d-4f6b-8e2a-1c5d7e9f0a3b"},
            "created": {"type": "string", "examples": ["2026-11-30T17:12:43.123456+00:00"]},
            "day": {"type": "string", "example": "2026-11-30"},
            "nested": {
                "default": {
                    "at": "2026-11-30T17:12:43Z",
                    "ids": ["A3F2B8C1-9A4D-4F6B-8E2A-1C5D7E9F0A3B"],
                },
            },
        },
    }

    assert export_openapi.normalize(schema) == {
        "properties": {
            "id": {"type": "string", "default": export_openapi.UUID_PLACEHOLDER},
            "created": {"type": "string", "examples": [export_openapi.DATETIME_PLACEHOLDER]},
            "day": {"type": "string", "example": export_openapi.DATE_PLACEHOLDER},
            "nested": {
                "default": {
                    "at": export_openapi.DATETIME_PLACEHOLDER,
                    "ids": [export_openapi.UUID_PLACEHOLDER],
                },
            },
        },
    }


def test_normalize_keeps_everything_else():
    schema = {
        "description": "Created at 2026-11-30T17:12:43Z",  # only default/example values change
        "properties": {
            "status": {"type": "string", "default": "ok", "examples": ["ok", 3, None]},
            "id": {"type": "string", "format": "uuid"},
        },
    }

    assert export_openapi.normalize(schema) == schema


def test_render_is_stable_for_a_schema_with_uuid_and_timestamp_values():
    """An app whose models default to uuid4() / datetime.now() still exports identical JSON."""
    import subprocess
    import sys

    code = """
import sys
from datetime import UTC, date, datetime
from uuid import uuid4
from fastapi import FastAPI
from pydantic import BaseModel, Field
from convertly_api.export_openapi import render

class JobOut(BaseModel):
    id: str = Field(default=str(uuid4()), examples=[str(uuid4())])
    created: datetime = Field(default=datetime.now(UTC), examples=[datetime.now(UTC)])
    day: date = Field(default=date.today())

app = FastAPI()

@app.get("/job")
def job() -> JobOut:
    return JobOut()

sys.stdout.write(render(app))
"""
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            check=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        ).stdout
        for _ in range(2)
    ]

    assert outputs[0] == outputs[1]
    assert export_openapi.UUID_PLACEHOLDER in outputs[0]
    assert export_openapi.DATETIME_PLACEHOLDER in outputs[0]


def test_normalize_is_idempotent():
    schema = {
        "default": "3f2b8c1e-9a4d-4f6b-8e2a-1c5d7e9f0a3b",
        "examples": ["2026-11-30T17:12:43Z", "2026-11-30", "ok"],
    }

    once = export_openapi.normalize(schema)

    assert export_openapi.normalize(once) == once


def test_main_twice_leaves_the_file_untouched(tmp_path):
    output = tmp_path / "openapi.json"
    export_openapi.main([str(output)])
    first = output.read_bytes()
    os.utime(output, ns=(0, 0))  # a rewrite would bump the mtime

    export_openapi.main([str(output)])

    assert output.read_bytes() == first
    assert output.stat().st_mtime_ns == 0
