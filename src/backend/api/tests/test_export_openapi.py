import json

from convertly_api import error_docs, export_openapi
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
    pages = (tmp_path / "nested" / "error-codes.md").read_bytes()
    assert b"\r\n" not in pages
    assert pages.decode("utf-8") == error_docs.render()


def test_default_output_is_repo_docs():
    assert export_openapi.DEFAULT_OUTPUT.parts[-2:] == ("docs", "openapi.json")


def test_responses_use_named_models():
    schemas = app.openapi()["components"]["schemas"]

    assert set(schemas["HealthOut"]["properties"]) == {"status"}
    assert set(schemas["FormatsOut"]["properties"]) == {"categories", "formats", "converters"}
    assert set(schemas["TargetInfo"]["properties"]) == {
        "format",
        "label",
        "converter",
        "available",
        "reason",
    }
    assert set(schemas["LimitsOut"]["properties"]) == {
        "max_upload_size",
        "file_ttl_seconds",
        "session_storage_quota",
        "max_active_conversions",
        "max_batch_items",
        "max_batch_bytes",
        "max_zip_uncompressed_size",
        "max_zip_ratio",
        "max_open_batches",
        "max_input_size",
        "max_image_pixels",
        "max_media_duration",
        "conversion_timeout_seconds",
        "queue_timeout_seconds",
        "rate_limits",
    }
