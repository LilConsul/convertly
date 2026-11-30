import json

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
