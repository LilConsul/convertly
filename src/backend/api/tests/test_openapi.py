import re
from http import HTTPStatus
from typing import Any

import pytest

from convertly_api.main import app

OPERATION_IDS = {
    "health",
    "ready",
    "limits",
    "formats",
    "queue",
    "list_converters",
    "get_converter",
    "get_session",
    "create_token_session",
    "upload_file",
    "list_files",
    "download_file",
    "delete_file",
    "create_conversion",
    "list_conversions",
    "get_conversion",
    "cancel_conversion",
    "create_batch",
    "list_batches",
    "get_batch",
    "list_batch_items",
    "download_batch_archive",
    "cancel_batch",
    "share_conversion",
    "download_shared",
    "session_events",
    "conversion_events",
    "batch_events",
}
METHODS = ("get", "put", "post", "delete", "patch")
MUTATING = ("post", "put", "patch", "delete")


def operations(methods=METHODS):
    schema = app.openapi()
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method in methods:
                yield f"{method.upper()} {path}", path, operation


def test_operation_ids_are_the_function_names():
    ids = [operation["operationId"] for _, _, operation in operations()]

    assert len(ids) == len(set(ids))
    assert set(ids) == OPERATION_IDS


def test_every_operation_documents_400():
    for name, _, operation in operations():
        assert "400" in operation["responses"], name


def test_the_400_entry_is_one_coherent_error_body():
    for name, _, operation in operations():
        entry = operation["responses"]["400"]
        assert entry["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorResponseOut"
        }, name
        assert "invalid_request" in entry["description"], name
        assert "422" not in operation["responses"], name


def test_path_parameter_operations_document_404():
    seen = 0
    for name, path, operation in operations():
        if "{" in path:
            seen += 1
            assert "404" in operation["responses"], name
    assert seen


def test_mutating_operations_document_403():
    seen = 0
    for name, _, operation in operations(MUTATING):
        seen += 1
        entry = operation["responses"]["403"]
        assert "csrf_header_missing" in entry["description"], name
        example = entry["content"]["application/json"]["examples"]["csrf_header_missing"]
        assert example["value"]["errors"][0]["code"] == "csrf_header_missing", name
    assert seen


def test_every_limited_operation_documents_429_and_503():
    seen = 0
    for name, _, operation in operations():
        if operation["operationId"] in ("health", "ready"):
            assert "429" not in operation["responses"], name
            continue
        seen += 1
        entry = operation["responses"]["429"]
        assert set(entry["headers"]) == {
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "Retry-After",
        }, name
        assert "rate_limited" in entry["content"]["application/json"]["examples"], name
        unavailable = operation["responses"]["503"]["content"]["application/json"]["examples"]
        assert "service_unavailable" in unavailable, name
    assert seen


def test_read_operations_do_not_document_403():
    for name, _, operation in operations(("get",)):
        assert "403" not in operation["responses"], name


def test_every_error_response_has_an_example_with_its_code():
    checked = 0
    for name, _, operation in operations():
        for status, entry in operation["responses"].items():
            if int(status) < HTTPStatus.BAD_REQUEST:
                continue
            content = entry.get("content", {}).get("application/json")
            if content is None:  # Starlette's own bodyless 416, tested apart
                continue
            if content["schema"] != {"$ref": "#/components/schemas/ErrorResponseOut"}:
                continue
            examples = content["examples"]
            for key, example in examples.items():
                body = example["value"]
                assert body["status_code"] == int(status), (name, status)
                code = body["errors"][0]["code"]
                assert code == key, (name, status)
                assert f"`{code}`" in entry["description"], (name, status, code)
            for code in re.findall(r"`([a-z_]+)`:", entry["description"]):
                assert code in examples, (name, status, code)
            checked += 1
    assert checked


def test_models_have_examples():
    schemas = app.openapi()["components"]["schemas"]
    models = [
        name
        for name, schema in schemas.items()
        if name.endswith(("In", "Out")) and "enum" not in schema
    ]

    assert "ConversionIn" in models
    assert "FileOut" in models
    assert "FormatsOut" in models
    for name in models:
        assert schemas[name].get("examples") or _fields_have_examples(schemas[name]), name


def _fields_have_examples(schema: dict[str, Any]) -> bool:
    """A model without its own example is fine when every field carries one.

    Swagger builds the example from them; a field that only nests another model (a `$ref`, or a
    list of them) is checked on that model.
    """
    return all(
        "examples" in field or "$ref" in str(field)
        for field in schema.get("properties", {}).values()
    )


def test_catalog_models_have_field_examples():
    schemas = app.openapi()["components"]["schemas"]

    for name in ("TargetInfo", "FormatRow", "OptionInfo", "ConverterInfo"):
        assert _fields_have_examples(schemas[name]), name


def test_download_documents_range_and_caching():
    operation = app.openapi()["paths"]["/api/v1/files/{file_id}/content"]["get"]

    parameters = {p["name"] for p in operation["parameters"] if p["in"] == "header"}
    assert {"Range", "If-None-Match"} <= parameters
    responses = operation["responses"]
    assert {"200", "206", "304", "416"} <= set(responses)
    for status in ("200", "206"):
        assert {"ETag", "Accept-Ranges", "Content-Disposition"} <= set(responses[status]["headers"])
    assert "Content-Range" in responses["206"]["headers"]
    assert "ETag" in responses["304"]["headers"]


def test_unsatisfiable_range_answers_416_as_documented(client, make_png):
    created = client.post(
        "/api/v1/files", files={"file": ("a.png", make_png(), "application/octet-stream")}
    ).json()

    response = client.get(
        f"/api/v1/files/{created['id']}/content", headers={"Range": "bytes=999999-"}
    )

    assert response.status_code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
    documented = app.openapi()["paths"]["/api/v1/files/{file_id}/content"]["get"]["responses"][
        "416"
    ]
    assert response.headers["content-type"].split(";")[0] in documented["content"]


@pytest.mark.parametrize("path", ["/api/v1/health"])
def test_health_still_works(client, path):
    assert client.get(path).status_code == HTTPStatus.OK


def test_submit_takes_only_a_json_body():
    schema = app.openapi()
    operation = schema["paths"]["/api/v1/conversions"]["post"]

    content = operation["requestBody"]["content"]
    assert list(content) == ["application/json"]
    assert content["application/json"]["schema"] == {"$ref": "#/components/schemas/ConversionIn"}
    headers = {p["name"] for p in operation["parameters"] if p["in"] == "header"}
    assert "Idempotency-Key" in headers
    assert "Content-Digest" not in headers
